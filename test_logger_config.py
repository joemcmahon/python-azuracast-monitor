import logging
import os
import tempfile
import unittest
from unittest import mock

from logger_config import setup_logging


class SetupLoggingTest(unittest.TestCase):
    def setUp(self):
        root = logging.getLogger()
        urllib3_logger = logging.getLogger("urllib3")
        saved = (list(root.handlers), root.level, urllib3_logger.level)
        self.tmp = tempfile.TemporaryDirectory()

        def restore():
            for h in list(root.handlers):
                if h not in saved[0]:
                    h.close()
            root.handlers[:] = saved[0]
            root.setLevel(saved[1])
            urllib3_logger.setLevel(saved[2])
            self.tmp.cleanup()
        self.addCleanup(restore)

    def test_urllib3_stays_quiet_at_debug_so_webhook_tokens_do_not_leak(self):
        with mock.patch.dict(os.environ, {"LOG_LEVEL": "DEBUG"}):
            setup_logging(log_file=os.path.join(self.tmp.name, "t.log"))
        self.assertEqual(logging.getLogger().level, logging.DEBUG)
        self.assertGreaterEqual(
            logging.getLogger("urllib3.connectionpool").getEffectiveLevel(),
            logging.WARNING)
