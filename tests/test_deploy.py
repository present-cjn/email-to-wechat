import os
import unittest


ROOT = os.path.dirname(os.path.dirname(__file__))


class DeployTests(unittest.TestCase):
    def test_systemd_service_runs_column_create_draft_script(self):
        with open(os.path.join(ROOT, "deploy/systemd/email-to-wechat-column.service"), encoding="utf-8") as handle:
            service = handle.read()

        self.assertIn("WorkingDirectory=__PROJECT_DIR__", service)
        self.assertIn("ExecStart=/usr/bin/env bash scripts/column-create-draft.sh", service)
        self.assertIn("Type=oneshot", service)

    def test_systemd_timer_uses_default_publish_schedule(self):
        with open(os.path.join(ROOT, "deploy/systemd/email-to-wechat-column.timer"), encoding="utf-8") as handle:
            timer = handle.read()

        self.assertIn("OnCalendar=Mon,Wed,Fri 08:30:00", timer)
        self.assertIn("Persistent=true", timer)
        self.assertIn("Unit=email-to-wechat-column.service", timer)

    def test_systemd_install_script_replaces_project_directory_placeholder(self):
        with open(os.path.join(ROOT, "scripts/install-systemd-user-timer.sh"), encoding="utf-8") as handle:
            script = handle.read()

        self.assertIn("__PROJECT_DIR__", script)
        self.assertIn("systemctl --user enable --now", script)
        self.assertIn("loginctl show-user", script)


if __name__ == "__main__":
    unittest.main()
