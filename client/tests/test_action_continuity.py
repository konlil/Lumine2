from concurrent.futures import Future
from functools import partial
import sys
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from lumine2_client.env.action_continuity import (
    ActionContinuity, ContinuitySettings, LatencyEstimate, Observation, action_profile,
)
from lumine2_client.model.action_protocol import parse_output
from lumine2_client.model.inference import infer_action
from lumine2_client.run import _execute_batch


MOVING = [((0, 0, 0), ["w"])] * 6
STOP = [((0, 0, 0), [])] * 6


class Game:
    action_duration = 1 / 30

    def __init__(self):
        self.active_keys = {"w"}
        self.stop_event = Event()
        self.time = 0.20
        self.focus = 1
        self.freshness = None
        self.change_scene = False
        self.stalled = False

    def _release_keys(self, keys):
        self.active_keys.difference_update(keys)

    def continuity_focus(self):
        return self.focus

    def continuity_observation(self, visual_feedback):
        level = 110 if self.stalled else 106 + round(self.time * 20)
        return Observation(round(self.time*100), self.time if self.freshness is None else self.freshness,
                           (255,) * 8 if self.change_scene else (level,) * 8)

    def _assert_game_focus(self):
        pass

    def _check_realtime_input(self):
        pass

    def _execute_one_step(self, action):
        self.active_keys = set(action[1])
        self.time += self.action_duration

    def _execute_no_op_action(self):
        self.active_keys.clear()

    def step(self, action, *, keep_inputs=None, on_slice=None, on_batch_complete=None):
        for slice_action in action:
            self._execute_one_step(slice_action)
            if on_slice is not None:
                on_slice(slice_action)
        if on_batch_complete is not None:
            on_batch_complete()
        if keep_inputs is None or not keep_inputs():
            self._execute_no_op_action()


class ActionContinuityTests(unittest.TestCase):
    def setUp(self):
        self.game = Game()
        self.adapter = ActionContinuity(ContinuitySettings("adaptive", 250), action_profile({"W": "continuous"}))

    def run_handoff(self, ready_at, *, action=MOVING, reply=MOVING, fail=None, prediction=1.0,
                    ready=False, reasoning=False, batch_finished_at=None, takeover=None):
        next_reply = Future()
        record = {}
        samples = []
        result = (None, reply, {"reasoning_emitted": reasoning})

        def advance(_, *, timeout):
            self.game.time += timeout
            samples.append(set(self.game.active_keys))
            if fail:
                fail(next_reply)
            elif self.game.time >= ready_at:
                next_reply.set_result(result)

        if ready:
            next_reply.set_result(result)
        keep = self.adapter.handoff(self.game, action, next_reply, 0, prediction, 1,
                                    Observation(1, .01, (100,) * 8), record,
                                    batch_finished_at=batch_finished_at,
                                    clock=lambda: self.game.time, wait_for_reply=advance, takeover=takeover)
        if not keep:
            self.game.active_keys.clear()
        return keep, record, samples

    def test_default_handoff_stops_only_as_before(self):
        next_reply = Future()
        trace = {}
        _execute_batch(self.game, MOVING, trace, {"w"}, next_reply)
        self.assertEqual(set(), self.game.active_keys)
        self.assertNotIn("action_continuity", trace)
        self.assertFalse(next_reply.done())

    def test_ready_low_latency_has_no_grace(self):
        keep, record, waits = self.run_handoff(0.15, ready=True)
        self.assertTrue(keep)
        self.assertEqual([], waits)
        self.assertNotIn("extension", record)

    def test_300_to_1000ms_join_or_stop_at_cap(self):
        for late in (0.30, 0.42, 0.63, 1.00):
            with self.subTest(latency=late):
                self.game = Game()
                keep, record, waits = self.run_handoff(late)
                self.assertLessEqual(record["extension"]["duration_ms"], 250.001)
                self.assertEqual(waits, [{"w"}] * len(waits))
                self.assertEqual(keep, late <= .45)

    def test_default_budget_is_180_ms_from_slice_completion(self):
        self.adapter = ActionContinuity(ContinuitySettings("adaptive"), action_profile({"W": "continuous"}))
        self.assertEqual(180, self.adapter.settings.max_extension_ms)
        self.game.time = .26  # The handoff starts 60 ms after the sixth slice.
        keep, record, _ = self.run_handoff(1.0, batch_finished_at=.20, reasoning=True)
        self.assertFalse(keep)
        self.assertEqual("extension_budget_elapsed", record["reason"])
        self.assertAlmostEqual(.38, self.game.time)
        self.assertAlmostEqual(120, record["extension"]["duration_ms"])

    def test_reasoning_reply_releases_held_movement(self):
        for ready in (False, True):
            with self.subTest(ready_at_boundary=ready):
                self.game = Game()
                keep, record, _ = self.run_handoff(.33, ready=ready, reasoning=True)
                self.assertFalse(keep)
                self.assertEqual("successor_reasoned", record["reason"])
                self.assertEqual(set(), self.game.active_keys)

    def test_slow_reasoning_does_not_enter_the_action_latency_estimate(self):
        estimate, action_only = LatencyEstimate(), LatencyEstimate()
        for action_latency, thought_latency in ((.31, 12.0), (.44, 30.0), (.26, 3.0)):
            estimate.observe(thought_latency, reasoning_emitted=True)
            estimate.observe(action_latency)
            action_only.observe(action_latency)
            self.assertEqual((estimate.mean, estimate.tail, estimate.seconds),
                             (action_only.mean, action_only.tail, action_only.seconds))

    def test_inference_records_empty_official_thought_markers(self):
        action = "<|action_start|>0 0 0<|action_sep|>W<|action_end|>"
        for prefix, expected in (("", False), ("<think>\n</think>", False),
                                 ("<|thought_start|> Look ahead. <|thought_end|>", True),
                                 ("<|thought_start|>   <|thought_end|>", True)):
            with self.subTest(prefix=prefix):
                model = SimpleNamespace(complete=lambda *args, **kwargs: prefix + action, mode="reasoning")
                _, slices, record = infer_action(model, None, "", {}, 0, lambda _: None, parse_output)
                self.assertNotIn("error", record)
                self.assertEqual(6, len(slices))
                self.assertIs(expected, record["reasoning_emitted"])

    @unittest.skipUnless(sys.platform == "win32", "the game's input environment requires Windows")
    def test_six_slice_timing_excludes_wait_in_default_and_adaptive_modes(self):
        from lumine2_client.env.game_env import GeneralGameEnv

        for adaptive in (False, True):
            with self.subTest(adaptive=adaptive):
                self.game = Game()
                self.game.step = partial(GeneralGameEnv.step, self.game)
                reply, timing = Future(), {}

                def wait_for_reply(_, *, timeout):
                    self.game.time = min(.48, self.game.time + timeout)
                    if self.game.time == .48:
                        reply.set_result((None, MOVING, {}))

                def clock():
                    return self.game.time

                handoff = partial(self.adapter.handoff, clock=clock, wait_for_reply=wait_for_reply)
                with (patch("lumine2_client.run.time.perf_counter", clock),
                      patch("lumine2_client.run.time.monotonic", clock),
                      patch("lumine2_client.run.wait", wait_for_reply),
                      patch.object(self.adapter, "handoff", handoff)):
                    _execute_batch(self.game, MOVING, timing, set(), reply,
                                   continuity=self.adapter if adaptive else None, predicted_latency=1.0)
                self.assertAlmostEqual(.4, timing["action_slices_finished_monotonic"])
                self.assertAlmostEqual(200, timing["action_slices_duration_ms"])
                self.assertAlmostEqual(0, timing["action_overrun_ms"])
                self.assertAlmostEqual(.48, timing["action_finished_monotonic"])
                if adaptive:
                    trace = timing["action_continuity"]
                    self.assertEqual(MOVING, trace["executed_frames"])
                    self.assertAlmostEqual(80, trace["extension"]["duration_ms"])

    def test_jitter_never_replays_unprofiled_discrete_or_relative_events(self):
        for event in (((0, 0, 0), ["w", "LMB"]), ((7, -1, 1), ["w"]), ((0, 0, 0), ["w", "x"])):
            with self.subTest(event=event):
                self.game = Game()
                keep, record, waits = self.run_handoff(.61, action=MOVING[:-1] + [event])
                self.assertFalse(keep)
                self.assertEqual([], waits)
                self.assertEqual("no_continuous_intent", record["reason"])

    def test_explicit_stop_takes_over(self):
        keep, record, _ = self.run_handoff(.33, reply=STOP)
        self.assertFalse(keep)
        self.assertEqual("successor_stopped_or_changed_intent", record["reason"])
        self.assertEqual(set(), self.game.active_keys)

    def test_releases_when_fresh_frames_stop_showing_progress(self):
        self.game.stalled = True
        keep, record, _ = self.run_handoff(.60)
        self.assertFalse(keep)
        self.assertEqual("no_visual_progress", record["reason"])
        self.assertEqual(set(), self.game.active_keys)

    def test_focus_loss_scene_change_stale_capture_cancellation_and_disconnect_release(self):
        cases = {"focus_changed": lambda _: setattr(self.game, "focus", 2),
                 "scene_change": lambda _: setattr(self.game, "change_scene", True),
                 "stale_observation": lambda _: setattr(self.game, "freshness", 0),
                 "operator_stop": lambda _: self.game.stop_event.set(),
                 "inference_unavailable": lambda future: future.cancel()}
        for cause, fail in cases.items():
            with self.subTest(cause=cause):
                self.game = Game()
                keep, record, _ = self.run_handoff(.90, fail=fail)
                self.assertFalse(keep)
                self.assertEqual(cause, record["reason"])
                self.assertEqual(set(), self.game.active_keys)

    def test_unknown_profile_never_continues(self):
        self.adapter = ActionContinuity(ContinuitySettings("adaptive"), {})
        keep, _, waits = self.run_handoff(.41)
        self.assertFalse(keep)
        self.assertEqual([], waits)

    def test_pulse_default_filters_only_unlisted_plain_keys(self):
        for mode in ('adaptive', 'guarded'):
            for profile in ({'*': 'pulse', 'W': 'continuous', 'Space': 'model_timed'},
                            {'Space': 'model_timed', 'W': 'continuous', '*': 'pulse'}):
                adapter = ActionContinuity(ContinuitySettings(mode), action_profile(profile))
                held = ['w', 'space', 'shift', 'ctrl', 'alt', 'shiftright', 'LMB', 'RMB', 'MMB']
                keys = held + ['tab', 'b', 'esc', 'n', 'm', '1', 'f1']
                stroke = ((3, -2, 1), keys)
                adapter.begin_batch([stroke] * 6, 0, False, latency_ms=300)
                self.assertEqual([stroke] * 6, adapter.filter_pulses([stroke] * 6))
                adapter.begin_batch([stroke] * 6, 1, False, latency_ms=300)
                result = adapter.filter_pulses([stroke, stroke, STOP[0], stroke] + STOP[:2])
                self.assertEqual([((3, -2, 1), held)] * 2 + [STOP[0], stroke] + STOP[:2], result)

    def test_profiles_without_a_default_remain_explicit(self):
        adapter = ActionContinuity(ContinuitySettings('guarded'), action_profile({'Tab': 'pulse'}))
        adapter.filter_pulses([((0, 0, 0), ['m', 'tab'])] * 6)
        self.assertEqual([((0, 0, 0), ['m'])] * 6,
                         adapter.filter_pulses([((0, 0, 0), ['m', 'tab'])] * 6))
        with self.assertRaises(ValueError):
            action_profile({'*': 'continuous'})

    def test_inventory_press_crossing_batches_is_not_repressed_after_release(self):
        adapter = ActionContinuity(ContinuitySettings('guarded'), action_profile({'Tab': 'pulse'}))
        tab = ((0, 0, 0), ['tab'])

        def execute(index, frames):
            adapter.begin_batch(frames, index, False, latency_ms=580)
            timing = {}
            _execute_batch(self.game, frames, timing, set(), Future(), continuity=adapter)
            self.assertFalse(self.game.active_keys)
            return timing['action_continuity']

        first = STOP[:3] + [tab] * 3
        self.assertEqual(first, execute(957, first)['executed_frames'])
        second = [tab] * 4 + STOP[:2]
        trace = execute(958, second)
        self.assertEqual(STOP, trace['executed_frames'])
        self.assertEqual([tab] * 4 + STOP[:2], trace['model_frames'])
        self.assertEqual(first, execute(959, first)['executed_frames'])
        # Preserve mouse movement, other keys and an explicit new press after an empty slice.
        mixed = [((4, 0, 0), ['tab', 'w']), STOP[0], tab] + STOP[:3]
        self.assertEqual([((4, 0, 0), ['w'])] + mixed[1:], execute(960, mixed)['executed_frames'])

    def test_pulse_continuation_ends_on_skipped_observations_and_does_not_affect_other_keys(self):
        adapter = ActionContinuity(ContinuitySettings('guarded'), action_profile({'Tab': 'pulse'}))
        for index, pressed in [(0, True), (1, False), (2, False), (4, True)]:
            frames = [((0, 0, 0), ['tab', 'shift'])] * 6
            adapter.begin_batch(frames, index, False, latency_ms=400)
            timing = {}
            _execute_batch(self.game, frames, timing, set(), Future(), continuity=adapter)
            expected = ['tab', 'shift'] if pressed else ['shift']
            self.assertEqual([((0, 0, 0), expected)] * 6, timing['action_continuity']['executed_frames'])

    def guarded(self):
        self.adapter = ActionContinuity(ContinuitySettings('guarded', 550),
                                        action_profile({'W': 'continuous'}))

    def guarded_step(self, index, action=MOVING, *, reasoning=False, latency_ms=700, **kwargs):
        self.game = Game()
        self.game.active_keys = set(action[-1][1])
        self.adapter.begin_batch(action, index, reasoning, latency_ms=latency_ms)
        return self.run_handoff(kwargs.pop('ready_at', 1.5), action=action, **kwargs)

    def test_guarded_ramp_and_only_forward_during_small_camera_correction(self):
        self.guarded()
        run = [((4, -1, 0), ['w', 'shift'])] * 6
        for i, expected in enumerate([0, 100, 250, 550]):
            keep, trace, samples = self.guarded_step(i, run)
            self.assertFalse(keep)
            self.assertAlmostEqual(.2 + expected / 1000, self.game.time)
            self.assertTrue(all(held == {'w'} for held in samples))
            self.assertFalse(self.game.active_keys)
        keep, trace, _ = self.guarded_step(4, run, ready_at=.65)
        self.assertTrue(keep)
        self.assertEqual({'w'}, self.game.active_keys)
        keep, trace, _ = self.guarded_step(5, reply=STOP, ready_at=.28)
        self.assertFalse(keep)
        self.assertLessEqual(self.game.time, .2921)
        self.assertFalse(self.game.active_keys)
        self.assertFalse(self.guarded_step(6)[2])

    def test_guarded_does_not_coast_through_taps_turns_or_discrete_inputs(self):
        self.guarded()
        for bad in [STOP[:1] + MOVING[1:], [((12, 0, 0), ['w'])] * 6,
                    [((0, 0, 1), ['w'])] + MOVING[1:], [((0, 0, 0), ['s'])] * 6,
                    [((0, 0, 0), ['w', 'f'])] + MOVING[1:], [((0, 0, 0), ['w','LMB'])] * 6]:
            with self.subTest(bad=bad):
                self.guarded_step(0)
                self.assertFalse(self.guarded_step(1, bad)[2])
                self.assertFalse(self.guarded_step(2)[2])
        self.assertFalse(self.guarded_step(3, reasoning=True)[2])
        self.assertFalse(self.guarded_step(4)[2])
        self.assertFalse(self.guarded_step(6)[2])

    def test_guarded_takeover_and_slow_reply_clear_movement_history(self):
        self.guarded()
        for i in range(3):
            self.guarded_step(i)
        keep, trace, _ = self.guarded_step(3, takeover=lambda: self.game.time >= .24)
        self.assertFalse(keep)
        self.assertEqual('mouse_takeover', trace['reason'])
        self.assertLessEqual(self.game.time, .253)
        self.assertFalse(self.game.active_keys)
        self.assertFalse(self.guarded_step(4)[2])
        self.assertFalse(self.guarded_step(5, latency_ms=1500)[2])
        self.assertFalse(self.guarded_step(6)[2])

    def test_guarded_prediction_and_visual_stop_override_long_budget(self):
        self.guarded()
        for i in range(3):
            self.guarded_step(i)
        self.guarded_step(3, prediction=.31)
        self.assertAlmostEqual(.31, self.game.time)
        _, trace, _ = self.guarded_step(4, fail=lambda _: setattr(self.game, 'stalled', True))
        self.assertEqual('no_visual_progress', trace['reason'])
        self.assertFalse(self.game.active_keys)
        self.assertFalse(self.guarded_step(5)[2])
        with self.assertRaises(ValueError):
            ContinuitySettings('guarded', 601)
        with self.assertRaises(ValueError):
            ContinuitySettings('guarded', 550, False)

    def test_profile_validates_control_semantics(self):
        with self.assertRaises(ValueError):
            action_profile({"LMB": "continuous"})
        with self.assertRaises(ValueError):
            action_profile({"Escape": "pulse", "Esc": "model_timed"})
        for maximum in (-1, 251, 1000, True):
            with self.subTest(maximum=maximum):
                with self.assertRaises(ValueError):
                    ContinuitySettings.read({"mode": "adaptive", "max_extension_ms": maximum})
                with self.assertRaises(ValueError):
                    ContinuitySettings("adaptive", maximum)


if __name__ == "__main__":
    unittest.main()
