import unittest
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

import process_video


class FastVisualProcessingTests(unittest.TestCase):
    def test_stdio_uses_utf8_without_replacing_headline_output(self):
        stdout = Mock()
        stderr = Mock()
        with (
            patch.object(process_video.sys, "stdout", stdout),
            patch.object(process_video.sys, "stderr", stderr),
        ):
            process_video.configure_stdio()

        stdout.reconfigure.assert_called_once_with(encoding="utf-8", errors="strict")
        stderr.reconfigure.assert_called_once_with(encoding="utf-8", errors="replace")

    def test_frame_sampling_uses_media_time_not_nominal_frame_rate(self):
        capture = Mock()
        frame = object()
        capture.read.return_value = (True, frame)
        capture.get.return_value = 525.0

        ok, result, actual_time = process_video.read_frame_at_time(capture, 0.5)

        self.assertTrue(ok)
        self.assertIs(result, frame)
        self.assertEqual(actual_time, 0.525)
        capture.set.assert_called_once_with(process_video.cv2.CAP_PROP_POS_MSEC, 500.0)

    def test_speech_words_extend_nearby_clip_edges_with_padding(self):
        clips = [{"start": 10.0, "end": 50.0, "duration": 40.0}]
        transcript = [{
            "words": [
                {"start": 10.1, "end": 11.0, "text": "first"},
                {"start": 49.0, "end": 49.9, "text": "last"},
            ]
        }]

        process_video.refine_clip_boundaries(clips, transcript, 60.0)

        self.assertAlmostEqual(clips[0]["start"], 9.9)
        self.assertAlmostEqual(clips[0]["end"], 50.1)
        self.assertAlmostEqual(clips[0]["duration"], 40.2)

    def test_speech_boundary_padding_cannot_exceed_clip_duration_limit(self):
        clips = [{"start": 0.0, "end": 60.0, "duration": 60.0}]
        transcript = [{
            "words": [
                {"start": 0.1, "end": 1.0, "text": "first"},
                {"start": 59.0, "end": 59.9, "text": "last"},
            ]
        }]

        process_video.refine_clip_boundaries(clips, transcript, 60.0)

        self.assertEqual(clips[0], {"start": 0.0, "end": 60.0, "duration": 60.0})

    def test_rendered_audio_timing_is_verified(self):
        streams = [
            {"codec_type": "video", "start_time": "0", "duration": "30"},
            {"codec_type": "audio", "start_time": "0", "duration": "30"},
        ]
        with patch.object(
            process_video, "probe_streams",
            return_value=({"streams": streams, "format": {"duration": "30"}}, streams[0], True),
        ):
            process_video.validate_clip_sync(Path("aligned.mp4"))

        streams[1]["start_time"] = "0.5"
        with patch.object(
            process_video, "probe_streams",
            return_value=({"streams": streams, "format": {"duration": "30"}}, streams[0], True),
        ):
            with self.assertRaisesRegex(RuntimeError, "timing differs"):
                process_video.validate_clip_sync(Path("misaligned.mp4"))

    def test_fast_mode_skips_transcription_and_passes_selected_style(self):
        clip = {
            "start": 10.0,
            "end": 55.0,
            "duration": 45.0,
            "interestScore": 70.0,
            "features": {},
        }
        rendered_clip = {
            "filename": "test-highlight-01.mp4",
            "start": clip["start"],
            "end": clip["end"],
            "captionCount": 0,
        }
        with (
            patch.object(process_video.Path, "is_file", return_value=True),
            patch.object(process_video, "probe_streams", return_value=({}, {}, True)),
            patch.object(process_video, "get_video_duration", return_value=120.0),
            patch.object(process_video, "extract_audio_energy", return_value=[0.0] * 120),
            patch.object(process_video, "analyze_visual_motion", return_value=[0.0] * 120),
            patch.object(process_video, "detect_scenes", return_value=[]),
            patch.object(process_video, "analyze_profile", return_value={}),
            patch.object(process_video, "build_timeline", return_value=[]),
            patch.object(process_video, "score_candidates", return_value=[clip]),
            patch.object(process_video, "transcribe_selected_clips") as transcribe,
            patch.object(process_video, "render_clip", return_value=rendered_clip) as render,
        ):
            result = process_video.process_video(__file__, "fast_visual", "social")

        transcribe.assert_not_called()
        self.assertEqual(render.call_args.args[-5], "social")
        self.assertEqual(render.call_args.args[-4], "9:16")
        self.assertEqual(render.call_args.args[-3], 0.2)
        self.assertEqual(result["analysisMode"], "fast_visual")
        self.assertEqual(result["editingStyle"], "social")
        self.assertEqual(result["language"], "fast_visual")

    def test_clean_style_selects_clean_color_grade(self):
        profile = {"brightness": 128, "saturation": 100, "contrast": 50}

        filter_name, _ = process_video.choose_visual_treatment(
            profile, 70, "cinematic", "clean"
        )

        self.assertEqual(filter_name, "clean_creator")

    def test_output_formats_preserve_the_requested_aspect_ratio(self):
        self.assertEqual(process_video.OUTPUT_FORMATS, {
            "9:16": (720, 1280),
            "16:9": (1280, 720),
            "1:1": (1080, 1080),
        })

    def test_zoom_keyframes_span_the_full_clip_without_repeating(self):
        expression = process_video.zoom_expression("cinematic", [], 30)

        self.assertIn("min(on/720,1)", expression)
        self.assertNotIn("2*PI*on", expression)

    def test_audio_levels_are_bounded(self):
        self.assertEqual(process_video.audio_level(0.2, "Voice volume"), 0.2)
        with self.assertRaises(ValueError):
            process_video.audio_level(1.1, "Voice volume")

    def test_headline_uses_transcribed_content_in_hinglish(self):
        with patch.object(process_video, "emoji_font_available", return_value=True):
            headline, source = process_video.create_viral_headline(
                [{"start": 10, "end": 18, "text": "The secret to building better habits is starting small."}],
                {"start": 0, "end": 30},
                [],
                "habits-video.mp4",
            )

        self.assertIn("secret", headline)
        self.assertRegex(headline, r"[😳😱🤯👀]")
        self.assertRegex(headline, r"[\u0900-\u097f]")
        self.assertEqual(source, "transcript:suspense")

    def test_headline_fallback_uses_existing_clip_analysis(self):
        headline, source = process_video.create_viral_headline(
            [],
            {"start": 0, "end": 30},
            [{"time": 1, "visualMotion": 0.8, "audioEnergy": 0.2}],
            "motion-video.mp4",
        )

        self.assertRegex(headline, r"[\u0900-\u097f]")
        self.assertEqual(source, "visual-motion")

    def test_headlines_match_comedy_emotional_gaming_and_suspense_transcripts(self):
        examples = (
            ("He slipped on the floor and everyone laughed.", "funny", "slipped"),
            ("I miss my mother every day and her love made me strong.", "emotional", "mother"),
            ("In the final game he got the clutch kill and won the match.", "gaming", "clutch"),
            ("Nobody expected what happened next when she opened the box.", "suspense", "box"),
        )
        for index, (text, style, topic) in enumerate(examples):
            with self.subTest(style=style):
                headline, source = process_video.create_viral_headline(
                    [{"start": 0, "end": 20, "text": text}],
                    {"start": 0, "end": 30},
                    [],
                    f"sample-{index}.mp4",
                )
                self.assertIn(topic, headline.lower())
                self.assertRegex(headline, r"[\u0900-\u097f]")
                self.assertEqual(source, f"transcript:{style}")

    def test_headline_variation_uses_unique_video_context(self):
        clip = {"start": 0, "end": 30}
        first = process_video.create_viral_headline(
            [], clip, [], "video-one.mp4"
        )[0]
        second = process_video.create_viral_headline(
            [], clip, [], "video-two.mp4"
        )[0]

        self.assertNotEqual(first, second)

    def test_unsupported_emoji_are_skipped_without_losing_hinglish_text(self):
        with patch.object(process_video, "emoji_font_available", return_value=False):
            headline = process_video.remove_unsupported_emoji("ये clutch देखो! 🔥🎮")

        self.assertEqual(headline, "ये clutch देखो!")

    def test_headline_and_subscribe_are_added_to_existing_black_band(self):
        with tempfile.TemporaryDirectory() as directory:
            ass_path = Path(directory) / "headline.ass"
            process_video.create_ass_captions(
                [], 0, 30, ass_path, 720, 1280,
                "भाई, Action Starts Right Here! 🔥", 400,
            )
            text = ass_path.read_text(encoding="utf-8-sig")

        self.assertIn("ViralHeadline", text)
        self.assertIn("Noto Sans Devanagari", text)
        self.assertIn("भाई", text)
        self.assertIn("Action Starts Right\\NHere", text)
        self.assertIn("SUBSCRIBE", text)

    def test_headline_is_not_drawn_over_video_when_black_band_is_too_small(self):
        with tempfile.TemporaryDirectory() as directory:
            ass_path = Path(directory) / "headline.ass"
            process_video.create_ass_captions(
                [], 0, 30, ass_path, 720, 1280,
                "The Action Starts Right Here", 100,
            )
            text = ass_path.read_text(encoding="utf-8-sig")

        self.assertNotIn("Dialogue: 1,", text)


if __name__ == "__main__":
    unittest.main()
