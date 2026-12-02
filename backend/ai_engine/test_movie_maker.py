import unittest
from unittest.mock import patch

from movie_maker import make_filter_graph, transcribe


class MovieMakerFilterGraphTests(unittest.TestCase):
    def test_licensed_music_does_not_create_unmapped_source_audio(self):
        graph = make_filter_graph(
            count=2,
            segment_duration=30.35,
            transition=0.35,
            width=320,
            height=180,
            has_audio=True,
            audio_mode="licensed-music",
            music_index=2,
            target=60,
        )

        self.assertNotIn("acrossfade", graph)
        self.assertIn("[2:a:0]", graph)
        self.assertNotIn("[0:a:0]", graph)

    def test_original_audio_is_crossfaded_with_video_segments(self):
        graph = make_filter_graph(
            count=2,
            segment_duration=30.35,
            transition=0.35,
            width=320,
            height=180,
            has_audio=True,
            audio_mode="original",
            music_index=2,
            target=60,
        )

        self.assertIn("acrossfade", graph)
        self.assertIn("[0:a:0]", graph)
        self.assertIn("[1:a:0]", graph)
        self.assertIn("aresample=48000:async=1:first_pts=0", graph)
        self.assertIn("atrim=duration=30.350000", graph)

    def test_editing_style_adds_a_clean_professional_grade(self):
        graph = make_filter_graph(
            count=1,
            segment_duration=30.35,
            transition=0.35,
            width=320,
            height=180,
            has_audio=True,
            audio_mode="original",
            music_index=1,
            target=30,
            editing_style="clean",
        )

        self.assertIn("saturation=1.04", graph)

    def test_transcribe_falls_back_when_whisper_dll_is_blocked(self):
        original_import = __import__

        def block_whisper(name, *args, **kwargs):
            if name == "faster_whisper":
                raise ImportError("Application Control blocked the PyAV DLL.")
            return original_import(name, *args, **kwargs)

        with patch("builtins.__import__", side_effect=block_whisper):
            transcript, language, warning = transcribe("source.mp4", "small")

        self.assertEqual(transcript, [])
        self.assertEqual(language, "unavailable")
        self.assertIn("Application Control", warning)


if __name__ == "__main__":
    unittest.main()
