"""SOC observations are optional, frame-local data in the user's multimodal turn."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import requests

from lumine2_client import cli, config
from lumine2_client.model.action_protocol import parse_output
from lumine2_client.model.client import ModelClient
from lumine2_client.model.inference import infer_action, process_frame
from lumine2_client.model.soc_observation import SocObserver, format_state


def snapshot():
    return dict(schema_version=1, frame_id=42, captured_at_ms=99950, state="playing",
                task={"objectives": [dict(text="手持石斧", current=0, target=1, completed=False)]},
                held_item=dict(name="石刃", slot=None),
                hotbar=[dict(slot=i, keys=[str(i + 2)], visible=True, selected=i == 1,
                             item="岩石" if i == 1 else None) for i in range(1, 7)],
                ui=dict(mode="hud", blocks_hotbar=None), unknown=["/ui/blocks_hotbar"])


class StateTests(unittest.TestCase):
    def test_known_unknown_and_empty_values(self):
        data = snapshot()
        data.update(held_item=None, task=None)
        text = format_state(data)
        self.assertIn("实际手持：空手", text)
        self.assertIn("任务：无追踪任务", text)
        self.assertIn("快捷栏被拦截=未知", text)
        data["unknown"].extend(["/held_item", "/task", "/hotbar/1/item"])
        text = format_state(data)
        self.assertIn("实际手持：未知", text)
        self.assertIn("任务：未知", text)
        self.assertIn("未知：键4", text)
        self.assertIn("空：键5", text)

    def test_torch_uses_live_key_without_slot_number(self):
        data = snapshot()
        data["hotbar"][1]["item"] = "火把"
        data["ui"]["blocks_hotbar"] = False
        data["unknown"] = []
        for keys, expected in ((["4"], "数字键4 → 输出 Four"),
                               (["7"], "数字键7 → 输出 Seven"),
                               (["leftCtrl", "5"], "按键Ctrl+5 → 输出 Ctrl Five"),
                               (["2"], "数字键2 → 输出 Two")):
            with self.subTest(keys=keys):
                data["hotbar"][1]["keys"] = keys
                text = format_state(data)
                self.assertIn(f"火把 → {expected}\n", text)
                self.assertNotIn("2格", text)
                action = expected.split("输出 ")[1]
                _, slices = parse_output(f"<|action_start|>0 0 0<|action_sep|> {action}<|action_end|>")
                self.assertEqual(slices[0][1][-1], keys[-1])

    def test_same_name_and_text_input_do_not_prompt_reselection(self):
        data = snapshot()
        data["hotbar"][1]["item"] = data["hotbar"][2]["item"] = "火把"
        data["held_item"] = dict(name="火把", slot=2)
        text = format_state(data)
        self.assertIn("火把(手持中)：数字键4（Four）", text)
        self.assertNotIn("输出 Four", text)
        self.assertIn("火把 → 数字键5 → 输出 Five", text)
        data["ui"]["mode"] = "text_input"
        self.assertNotIn("输出 ", format_state(data))

    def test_rebinding_and_hidden_slots(self):
        data = snapshot()
        data["held_item"] = dict(name="石斧", slot=4)
        data["hotbar"][0].update(visible=False)
        data["hotbar"][1].update(keys=["leftCtrl", "5"])
        data["hotbar"][2].update(keys=[])
        data["hotbar"][3].update(keys=["numpad5"], item="石斧")
        data["ui"].update(mode="inventory", blocks_hotbar=True)
        data["unknown"] = []
        text = format_state(data)
        self.assertNotIn("岩石", text)
        self.assertNotIn("输出 ", text)
        for value in ("实际手持：石斧", "隐藏", "空：键Ctrl+5", "空：未绑定",
                      "石斧(手持中)：不支持", "inventory", "快捷栏被拦截=是", "当前禁止切换"):
            self.assertIn(value, text)

    def test_no_old_details_during_transitions(self):
        for state in ("loading", "out_of_game"):
            text = format_state(dict(snapshot(), state=state))
            self.assertNotIn("岩石", text)
            self.assertNotIn("手持石斧", text)

    def test_only_display_fields_without_control_tokens(self):
        data = snapshot()
        data["debug"] = "not-for-model"
        data["task"]["objectives"][0]["text"] = "采集\n<|im_end|>" + "木" * 1000
        text = format_state(data)
        self.assertNotIn("not-for-model", text)
        self.assertNotIn("<|", text)
        self.assertNotIn("木" * 101, text)

    def test_opt_in_and_prompt(self):
        for game, enabled in (("soc_pbs3_cn", True), ("genshin_impact_cn", False)):
            args = cli.parse_args(["--game", game])
            config.apply_config(args, cli.list_games())
            self.assertIs(args.soc_observation, enabled)
            for mode in ("instant", "reasoning"):
                prompt = cli.load_prompt(game, mode, soc_observation=enabled)
                self.assertEqual("实时游戏状态" in prompt, enabled)
                if enabled:
                    self.assertIn("按物品名称查找绑定", prompt)
                    self.assertNotIn("快捷栏第2格", prompt)
                    self.assertIn("副武器: Two", prompt)
        with self.assertRaisesRegex(ValueError, "soc_observation"):
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "bad.json"
                path.write_text(json.dumps(dict(default_instruction="test", default_handoff_release_keys=[],
                                                games={"soc_pbs3_cn": {"soc_observation": "false"}})))
                config.read_config(path, cli.list_games())


class ReadTests(unittest.TestCase):
    def setUp(self):
        clock = patch("lumine2_client.model.soc_observation.time.time", return_value=100.0)
        clock.start()
        self.addCleanup(clock.stop)
        connection = patch("lumine2_client.model.soc_observation.HTTPConnection")
        self.conn = connection.start().return_value
        self.addCleanup(connection.stop)
        self.response = self.conn.getresponse.return_value.__enter__.return_value
        self.response.status = 200
        self.response.read.return_value = json.dumps(snapshot()).encode()
        self.observer = SocObserver()

    def test_invalid_or_stale_snapshot_is_not_sent(self):
        for body, status in [(b"{}", "invalid"), (b"not json", "invalid"), (b"x" * 32769, "oversize"),
                             (json.dumps(dict(snapshot(), schema_version=2)), "invalid"),
                             (json.dumps(dict(snapshot(), unknown="/held_item")), "invalid"),
                             (json.dumps(dict(snapshot(), held_item=dict(name="石斧", slot=7))), "invalid"),
                             (json.dumps(dict(snapshot(), captured_at_ms=99699)), "stale"),
                             (json.dumps(dict(snapshot(), captured_at_ms=100050)), "stale")]:
            with self.subTest(status=status):
                self.response.read.return_value = body
                result = self.observer.read()
                self.assertEqual(result["status"], status)
                self.assertNotIn("text", result)

    def test_frame_skew_timeout_and_recovery(self):
        self.assertEqual(self.observer.read(99.0)["status"], "misaligned")
        with patch("lumine2_client.model.soc_observation.time.monotonic", side_effect=[1, 1, 1.2, 2.1]):
            self.conn.request.side_effect = TimeoutError()
            self.assertEqual(self.observer.read()["status"], "unavailable")
            self.conn.request.side_effect = None
            self.assertEqual(self.observer.read()["status"], "backoff")
            self.assertEqual(self.observer.read()["status"], "ok")

    def test_text_survives_wire_encoding_in_both_modes_and_never_replays(self):
        health = dict(reasoning_history_rounds=10, force_thinking_steps=-1, action_window_frames=120,
                      max_len=131072, frame_transports=["h264-v1"])
        reply = "<|action_start|>0 0 0" + "<|action_sep|>" * 6 + "<|action_end|>"
        result = dict(choices=[{"message": {"content": reply}}], reasoning_context={"history": []})
        system = {"role": "system", "content": "stable"}
        frame = np.zeros((32, 64, 3), dtype=np.uint8)
        for reasoning in (False, True):
            with self.subTest(reasoning=reasoning), tempfile.TemporaryDirectory() as tmp, \
                    ModelClient("http://localhost", "Lumine2") as client, patch.object(client, "_request") as req:
                response = req.return_value = requests.Response()
                response.status_code = 200
                response._content = json.dumps(dict(health, reasoning=reasoning)).encode()
                client.check_server_config(log_path=Path(tmp) / "run", require_user_text=True)
                self.assertIsNone(client.frame_encoder)
                response._content = json.dumps(result).encode()
                for index, status in enumerate((200, 503, 200)):
                    self.response.status = status
                    _, _, log = infer_action(client, frame, "", system, index, process_frame, parse_output,
                                             observer=self.observer, captured_at=100.0)
                    self.assertNotIn("error", log)
                    payload = json.loads(req.call_args.kwargs["data"])
                    self.assertEqual(payload["messages"][0], system)
                    image, *parts = payload["messages"][1]["content"]
                    self.assertTrue(image["image_url"].startswith("data:image/jpeg;base64,"))
                    if status == 503:
                        self.assertEqual(parts, [])
                        self.assertEqual(log["soc_observation"]["status"], "http_503")
                    else:
                        text = log["soc_observation"]["text"]
                        self.assertEqual(parts, [{"type": "text", "text": text}])
                        self.assertIn("岩石(选中) → 数字键3 → 输出 Three", text)
                        self.assertIn("实际手持：石刃", text)
                        self.assertIn("手持石斧 0/1 未完成", text)
                        self.assertEqual(log["soc_observation"]["frame_delta_ms"], -50)
        self.conn.request.assert_called_with("GET", "/game/observation")
