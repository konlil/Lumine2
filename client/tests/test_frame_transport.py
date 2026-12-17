"""Exercise the wire format against the real CPU decoder, without a GPU or game."""
import base64
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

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
        env = patch.dict(os.environ, {'LUMINE_FRAME_TRANSPORT': 'auto', 'LUMINE_H264_CRF': '26',
                                      'LUMINE_H264_KEYINT': '30'})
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
            try:
                body, packet = unpack(wire)
                self.decoder.restore(body, packet)
            except FrameRejected:
                response.status_code = 409
                response.headers['X-Lumine-Frame-Error'] = 'resync'
                return response
            response.headers['X-Lumine-Frame-Id'] = self.decoder.reference
        self.received.append(body)
        reply = '<|action_start|>0 0 0' + '<|action_sep|>' * 6 + '<|action_end|>'
        response._content = orjson.dumps({'choices': [{'message': {'content': reply}}],
                                          'reasoning_context': {'history': []}})
        return response

    def send(self, image, index=0, *, observer=None):
        _, _, record = infer_action(self.client, image, '', self.system, index, process_frame, parse_output,
                                    observer=observer)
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

    def negotiate(self, *, text=False):
        self.health['frame_transports'] = ['h264-v1']
        if text:
            self.health['h264_user_text'] = True
        self.client.check_server_config(log_path=self.log, require_user_text=text)
        self.assertIsNotNone(getattr(self.client, 'frame_encoder', None), 'No negotiated encoder')
        from sash.frame_transport import FrameDecoder
        self.decoder = FrameDecoder()

    @unittest.skipUnless(av, 'Requires PyAV and Pillow')
    def test_live_text_is_frame_local_in_both_modes(self):
        for reasoning in (False, True):
            with self.subTest(reasoning=reasoning):
                self.health.update(reasoning=reasoning, reasoning_history_rounds=15)
                self.negotiate(text=True)
                observer = Mock()
                for index, text in enumerate(('任务：点火\n实际手持：石刃', '火把 → 数字键4 → 输出 Four',
                                              None, '实际手持：火把')):
                    observer.read.return_value = dict(status='ok', text=text) if text else dict(status='http_503')
                    timing = self.send(self.image, index, observer=observer)
                    self.assertEqual(timing['frame_type'], 'key' if index == 0 else 'delta')
                    header = orjson.loads(self.sent[-1].split(b'\n', 1)[0])
                    self.assertEqual(len(header['messages']), 2 if index == 0 else 1)
                    expected = [{'type': 'text', 'text': text}] if text else []
                    self.assertEqual(header['messages'][-1]['content'], expected)
                    user = self.received[-1]['messages'][-1]
                    self.assertEqual(user['content'][1:], expected)
                    if reasoning:
                        self.assertEqual(user['observation_index'], index)
                    else:
                        self.assertTrue(header['action_only'])

    @unittest.skipUnless(av, 'Requires PyAV and Pillow')
    def test_resync_preserves_original_image_and_current_text(self):
        self.negotiate(text=True)
        observer = Mock()
        observer.read.side_effect = [dict(text='旧状态'), dict(text='新状态'), dict(text='恢复')]
        self.send(self.image, observer=observer)
        self.decoder.reset()
        timing = self.send(self.image, 1, observer=observer)
        self.assertEqual(timing['frame_type'], 'jpeg_resync')
        self.assertEqual(observer.read.call_count, 2)
        self.assertEqual(len(self.received), 2)
        self.assertEqual(self.received[-1]['messages'][-1]['content'], [
            {'type': 'image_url', 'image_url': 'data:image/jpeg;base64,' + process_frame(self.image)},
            {'type': 'text', 'text': '新状态'},
        ])
        self.assertEqual(self.send(self.image, 2, observer=observer)['frame_type'], 'key')
        self.assertEqual(self.received[-1]['messages'][-1]['content'][1]['text'], '恢复')

    def test_text_requires_explicit_capability_and_respects_jpeg(self):
        self.health['frame_transports'] = ['jpeg', 'h264-v1']
        for setting, flag in (('auto', False), ('h264', 'true'), ('jpeg', True)):
            with self.subTest(setting=setting, flag=flag), patch.dict(os.environ, {'LUMINE_FRAME_TRANSPORT': setting}):
                self.health['h264_user_text'] = flag
                self.client.check_server_config(log_path=self.log, require_user_text=True)
                self.assertIsNone(self.client.frame_encoder)
                observer = Mock()
                observer.read.return_value = dict(text='火把')
                self.assertEqual(self.send(self.image, observer=observer)['frame_type'], 'jpeg')
                self.assertEqual(self.received[-1]['messages'][-1]['content'][1]['text'], '火把')

    def test_server_only_accepts_one_bounded_text_block(self):
        import zlib
        from sash.frame_transport import FrameRejected, MAX_TEXT_BYTES, unpack
        packet = b'packet'
        meta = dict(base=None, width=320, height=192, crc32=zlib.crc32(packet))
        part = {'type': 'text', 'text': '火把'}
        for invalid in ('text', [part, part], [None], [dict(part, text=42)],
                        [dict(part, image_url='extra')], [{'type': 'image_url', 'image_url': 'extra'}],
                        [dict(part, text='火' * (MAX_TEXT_BYTES // 3 + 1))]):
            messages = [self.system, dict(role='user', content=invalid)]
            wire = orjson.dumps(dict(frame_meta=meta, messages=messages)) + b'\n' + packet
            with self.assertRaises(FrameRejected):
                unpack(wire)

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
