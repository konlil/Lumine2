"""Exercise the wire format against the real CPU decoder, without a GPU or game."""
import base64
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import cv2
import numpy as np
import orjson
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'server'))
from lumine2_client.model.client import ModelClient
from lumine2_client.model.inference import infer_action, process_frame
from lumine2_client.model.action_protocol import parse_output

try:
    import av
    from PIL import Image
except ImportError:
    av = None


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.log = Path(self.tmp.name) / 'run'
        self.client = ModelClient('http://localhost:8000', 'Lumine2')
        self.addCleanup(self.client.close)
        self.health = dict(reasoning=False, action_window_frames=135, force_thinking_steps=-1, max_len=131072)
        self.system = {'role': 'system', 'content': 'Collect wood.\nRead the HUD.'}
        self.image = np.random.default_rng(13).integers(0, 256, (192, 320), np.uint8)
        self.image = cv2.cvtColor(self.image, cv2.COLOR_GRAY2BGR)
        self.received = []
        self.sent = []
        self.client._request = self.handle
        env = patch.dict(os.environ, {'LUMINE_FRAME_TRANSPORT': 'auto', 'LUMINE_H264_CRF': '26'})
        env.start()
        self.addCleanup(env.stop)

    def handle(self, method, url, **kw):
        response = requests.Response()
        response.status_code = 200
        if method == 'get':
            response._content = orjson.dumps(self.health)
            return response
        if url.endswith('/reset'):
            return response
        wire = kw['data']
        self.sent.append(wire)
        if kw['headers']['Content-Type'] == 'application/json':
            body = json.loads(wire)
        else:
            from sash.frame_transport import MEDIA_TYPE, FrameRejected, unpack
            self.assertEqual(kw['headers']['Content-Type'], MEDIA_TYPE)
            body, packet = unpack(wire)
            try:
                self.decoder.restore(body, packet)
            except FrameRejected:
                response.status_code = 409
                response.headers['X-Lumine-Frame-Error'] = 'resync'
                return response
            response.headers['X-Lumine-Frame-Id'] = self.decoder.reference
        self.received.append(body)
        reply = '<|action_start|>0 0 0' + '<|action_sep|>' * 6 + '<|action_end|>'
        response._content = orjson.dumps({'choices': [{'message': {'content': reply}}]})
        return response

    def send(self, image, index=0):
        _, _, record = infer_action(self.client, image, '', self.system, index, process_frame, parse_output)
        self.assertNotIn('error', record, record.get('error'))
        messages = self.received[-1]['messages']
        self.assertEqual(messages[0], self.system)
        url = messages[1]['content'][0]['image_url']
        self.assertTrue(url.startswith('data:image/jpeg;base64,'))
        pixels = cv2.imdecode(np.frombuffer(base64.b64decode(url.split(',')[1]), np.uint8), 1)
        self.assertEqual(pixels.shape, image.shape)
        self.assertGreater(cv2.PSNR(image, pixels), 24)
        return record['transport_timing']

    def test_old_server_receives_original_json(self):
        self.client.check_server_config(log_path=self.log)
        self.send(self.image)
        self.assertEqual(json.loads(self.sent[0])['messages'][1]['content'][0]['image_url'],
                         'data:image/jpeg;base64,' + process_frame(self.image))

    def negotiate(self):
        self.health['frame_transports'] = ['h264-v1']
        self.client.check_server_config(log_path=self.log)
        self.assertIsNotNone(getattr(self.client, 'frame_encoder', None), 'No negotiated encoder')
        from sash.frame_transport import FrameDecoder
        self.decoder = FrameDecoder()

    @unittest.skipUnless(av, 'Requires PyAV and Pillow')
    def test_delta_cut_resize_and_reset(self):
        self.negotiate()
        first = self.send(self.image)
        self.assertEqual(first['frame_type'], 'key')
        edited = self.image.copy()
        edited[20:60, 8:45] = (12, 115, 232)
        delta = self.send(edited, 1)
        self.assertEqual(delta['frame_type'], 'delta')
        self.assertLess(delta['request_bytes'], first['request_bytes'] // 2)
        self.send(255 - self.image, 2)
        self.assertEqual(self.send(edited[:-1, :-1], 3)['frame_type'], 'key')
        self.client.reset()
        self.assertEqual(self.send(edited[:-1, :-1], 4)['frame_type'], 'key')

    @unittest.skipUnless(av, 'Requires PyAV and Pillow')
    def test_prompt_change_starts_new_chain_and_jpeg_setting_overrides_auto(self):
        self.negotiate()
        self.send(self.image)
        self.system['content'] = '观察地图上的任务说明。'
        self.assertEqual(self.send(self.image, 1)['frame_type'], 'key')
        self.assertEqual(self.send(self.image, 2)['frame_type'], 'delta')
        with patch.dict(os.environ, {'LUMINE_FRAME_TRANSPORT': 'jpeg'}):
            self.client.check_server_config(log_path=self.log)
        self.assertEqual(self.send(self.image, 3)['frame_type'], 'jpeg')

    @unittest.skipUnless(av, 'Requires PyAV and Pillow')
    def test_missing_reference_replays_only_rejected_frame(self):
        self.negotiate()
        self.send(self.image)
        self.decoder.reset()
        self.send(self.image, 1)
        self.assertEqual(len(self.sent), 3)
        self.assertEqual(len(self.received), 2)
        self.assertEqual(self.send(self.image, 2)['frame_type'], 'key')
        with patch.object(self.client, '_request', side_effect=requests.Timeout('no reply')):
            _, _, failed = infer_action(self.client, self.image, '', self.system, 3, process_frame, parse_output)
        self.assertIn('error', failed)
        self.assertEqual(self.send(self.image, 4)['frame_type'], 'key')

    @unittest.skipUnless(av, 'Requires PyAV and Pillow')
    def test_reordered_and_corrupted_deltas_never_reach_model(self):
        self.negotiate()
        from sash.frame_transport import FrameRejected, unpack
        self.send(self.image)
        self.send(self.image, 1)
        body, packet = unpack(self.sent[1])
        with self.assertRaises(FrameRejected):
            self.decoder.restore(body, packet)
        with self.assertRaises(FrameRejected):
            body, packet = unpack(self.sent[0][:-20])
            self.decoder.restore(body, packet)
