import unittest

from discord_text import escape_markdown


class TestEscapeMarkdown(unittest.TestCase):
    def test_real_outer_limits_title(self):
        # Discord rendered this as italic "gestures_directions".
        self.assertEqual(escape_markdown("_gestures_directions_"),
                         r"\_gestures\_directions\_")

    def test_common_markup_is_escaped(self):
        cases = {
            "**bold**": r"\*\*bold\*\*",
            "~~gone~~": r"\~\~gone\~\~",
            "||spoiler||": r"\|\|spoiler\|\|",
            "`code`": r"\`code\`",
            "[x](http://e.x)": r"\[x\](http://e.x)",
            "# Heading": r"\# Heading",
            "> quote": r"\> quote",
            "- item": r"\- item",
            "back\\slash": "back\\\\slash",
        }
        for raw, escaped in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(escape_markdown(raw), escaped)

    def test_plain_text_unchanged(self):
        for s in ("Silber", "Christian Doil", "e|m (I)", "Jörg Erren", ""):
            with self.subTest(s=s):
                self.assertEqual(escape_markdown(s).replace("\\|", "|"), s)


if __name__ == "__main__":
    unittest.main()
