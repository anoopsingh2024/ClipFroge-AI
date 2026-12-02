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
        self.assertEqual(render.call_args.args[-1], "social")
        self.assertEqual(result["analysisMode"], "fast_visual")
        self.assertEqual(result["editingStyle"], "social")
        self.assertEqual(result["language"], "fast_visual")

    def test_clean_template_selects_clean_color_grade(self):
        profile = {"brightness": 128, "saturation": 100, "contrast": 50}

        filter_name, _ = process_video.choose_visual_treatment(
            profile, 70, "cinematic", "clean"
        )

        self.assertEqual(filter_name, "clean_creator")


if __name__ == "__main__":
    unittest.main()
