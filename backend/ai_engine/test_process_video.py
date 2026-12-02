import unittest
from unittest.mock import patch

import process_video


class FastVisualProcessingTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
