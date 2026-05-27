"""Unit tests pra scripts/clickup_bootstrap_cli.py — Story E0.S8.

Mocka urllib.request.urlopen pra evitar chamadas HTTP reais.
Cobre AC1..AC12 onde testável sem rede.
"""
from __future__ import annotations

import io
import json
import os
import sys
import unittest
from unittest.mock import patch, MagicMock

# Permite importar o script da pasta scripts/
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))

# pylint: disable=import-error,wrong-import-position
import clickup_bootstrap_cli as cli  # noqa: E402


class _FakeResponse:
    """Mock pra urllib response context manager."""

    def __init__(self, status, body_dict=None, length=None):
        self.status = status
        self._body = json.dumps(body_dict).encode('utf-8') if body_dict is not None else b''
        self.length = length if length is not None else len(self._body)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self._body


def _fake_urlopen(responses):
    """Factory pra mock urlopen que devolve responses em sequência."""
    iterator = iter(responses)

    def _impl(req, timeout=None):
        nxt = next(iterator)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt
    return _impl


# ============================================================
# AC2 + AC3: argparse + help
# ============================================================

class TestArgparse(unittest.TestCase):

    def test_help_shows_all_options(self):
        parser = cli._build_parser()
        help_text = parser.format_help()
        for opt in ('--url', '--token', '--dry-run', '--scope', '--json',
                    '--interval', '--max-wait'):
            self.assertIn(opt, help_text)

    def test_missing_url_exits_bad_args(self):
        # Patch env pra não usar defaults
        with patch.dict(os.environ, {'SPALLA_URL': '', 'SPALLA_ADMIN_TOKEN': 'tok'},
                        clear=False):
            with patch.object(sys, 'stderr', new_callable=io.StringIO):
                rc = cli.main(['--token', 'tok'])
        self.assertEqual(rc, cli.EXIT_BAD_ARGS)

    def test_missing_token_exits_bad_args(self):
        with patch.dict(os.environ, {'SPALLA_URL': 'http://x', 'SPALLA_ADMIN_TOKEN': ''},
                        clear=False):
            with patch.object(sys, 'stderr', new_callable=io.StringIO):
                rc = cli.main(['--url', 'http://x'])
        self.assertEqual(rc, cli.EXIT_BAD_ARGS)


# ============================================================
# AC5: dry-run
# ============================================================

class TestDryRun(unittest.TestCase):

    def test_dry_run_success(self):
        counters = {'members': 6, 'spaces': 4, 'lists': 54, 'tasks': 4823,
                    'estimated_real_run_duration_min': 95}
        with patch('urllib.request.urlopen',
                   side_effect=_fake_urlopen([_FakeResponse(200, counters)])):
            with patch.object(sys, 'stdout', new_callable=io.StringIO) as out:
                rc = cli.run_dry_run('http://x', 'tok', 'full')
        self.assertEqual(rc, cli.EXIT_OK)
        # Texto contém pelo menos algum counter
        self.assertIn('tasks', out.getvalue().lower())

    def test_dry_run_http_error(self):
        import urllib.error
        with patch('urllib.request.urlopen',
                   side_effect=_fake_urlopen([
                       urllib.error.HTTPError('http://x', 500, 'srv err', {}, None)
                   ])):
            with patch.object(sys, 'stderr', new_callable=io.StringIO):
                rc = cli.run_dry_run('http://x', 'tok', 'full')
        self.assertEqual(rc, cli.EXIT_ERROR_OR_ABORTED)


# ============================================================
# AC6+AC7+AC8: bootstrap polling + exit codes
# ============================================================

class TestBootstrapPolling(unittest.TestCase):

    def _mock_responses(self, *response_sequence):
        return patch('urllib.request.urlopen',
                     side_effect=_fake_urlopen(list(response_sequence)))

    def test_bootstrap_finished_exit_0(self):
        responses = [
            _FakeResponse(202, {'job_id': 'j1', 'estimated_duration_min': 1}),
            _FakeResponse(200, {'metadata': {'current_phase': 'tasks',
                                              'counters': {'tasks_processed': 100},
                                              'outcome': None}}),
            _FakeResponse(200, {'metadata': {'current_phase': 'finished',
                                              'counters': {'tasks_processed': 5000},
                                              'outcome': 'finished'}}),
        ]
        with patch('time.sleep'):  # pula sleep
            with self._mock_responses(*responses):
                with patch.object(sys, 'stdout', new_callable=io.StringIO):
                    rc = cli.run_bootstrap('http://x', 'tok', 'full',
                                            interval=0, max_wait=60)
        self.assertEqual(rc, cli.EXIT_OK)

    def test_bootstrap_finished_with_errors_exit_1(self):
        responses = [
            _FakeResponse(202, {'job_id': 'j1', 'estimated_duration_min': 1}),
            _FakeResponse(200, {'metadata': {'current_phase': 'tasks',
                                              'counters': {},
                                              'outcome': 'finished_with_errors'}}),
        ]
        with patch('time.sleep'):
            with self._mock_responses(*responses):
                with patch.object(sys, 'stdout', new_callable=io.StringIO):
                    rc = cli.run_bootstrap('http://x', 'tok', 'full',
                                            interval=0, max_wait=60)
        self.assertEqual(rc, cli.EXIT_PARTIAL_OR_UNREACHABLE)

    def test_bootstrap_error_exit_2(self):
        responses = [
            _FakeResponse(202, {'job_id': 'j1', 'estimated_duration_min': 1}),
            _FakeResponse(200, {'metadata': {'outcome': 'error'}}),
        ]
        with patch('time.sleep'):
            with self._mock_responses(*responses):
                with patch.object(sys, 'stdout', new_callable=io.StringIO):
                    rc = cli.run_bootstrap('http://x', 'tok', 'full',
                                            interval=0, max_wait=60)
        self.assertEqual(rc, cli.EXIT_ERROR_OR_ABORTED)


# ============================================================
# AC11: timeout absoluto
# ============================================================

class TestTimeout(unittest.TestCase):

    def test_max_wait_returns_124(self):
        # Mock: POST OK, status sempre None outcome (job nunca termina)
        post_resp = _FakeResponse(202, {'job_id': 'j1', 'estimated_duration_min': 1})
        running = _FakeResponse(200, {'metadata': {'outcome': None,
                                                    'current_phase': 'tasks',
                                                    'counters': {}}})
        # max_wait=1, interval=0 → ciclo entra, dorme zero, próximo loop estoura
        with patch('time.time', side_effect=[0.0, 100.0, 200.0]):  # elapsed grande
            with patch('time.sleep'):
                with patch('urllib.request.urlopen',
                           side_effect=_fake_urlopen([post_resp, running])):
                    with patch.object(sys, 'stdout', new_callable=io.StringIO):
                        with patch.object(sys, 'stderr', new_callable=io.StringIO):
                            rc = cli.run_bootstrap('http://x', 'tok', 'full',
                                                    interval=0, max_wait=1)
        self.assertEqual(rc, cli.EXIT_TIMEOUT)


# ============================================================
# AC10: backend unreachable após N polls falhos
# ============================================================

class TestBackendUnreachable(unittest.TestCase):

    def test_5_consecutive_url_errors_returns_1(self):
        import urllib.error
        post_resp = _FakeResponse(202, {'job_id': 'j1', 'estimated_duration_min': 1})
        url_err = urllib.error.URLError('connection refused')
        responses = [post_resp] + [url_err] * 5
        with patch('time.sleep'):
            with patch('urllib.request.urlopen',
                       side_effect=_fake_urlopen(responses)):
                with patch.object(sys, 'stdout', new_callable=io.StringIO):
                    with patch.object(sys, 'stderr', new_callable=io.StringIO):
                        rc = cli.run_bootstrap('http://x', 'tok', 'full',
                                                interval=0, max_wait=3600)
        self.assertEqual(rc, cli.EXIT_PARTIAL_OR_UNREACHABLE)


# ============================================================
# AC9: --json modo emite JSONL
# ============================================================

class TestJsonMode(unittest.TestCase):

    def test_dry_run_emits_jsonl(self):
        cli._json_mode = True
        counters = {'tasks': 100}
        with patch('urllib.request.urlopen',
                   side_effect=_fake_urlopen([_FakeResponse(200, counters)])):
            captured = io.StringIO()
            with patch.object(sys, 'stdout', new=captured):
                cli.run_dry_run('http://x', 'tok', 'full')
        output = captured.getvalue()
        cli._json_mode = False  # reset
        # Cada linha deve ser JSON válido
        lines = [l for l in output.strip().split('\n') if l]
        self.assertGreaterEqual(len(lines), 1)
        for line in lines:
            parsed = json.loads(line)
            self.assertIn('ts', parsed)
            self.assertIn('outcome', parsed)
        # Última linha tem outcome != None
        last = json.loads(lines[-1])
        self.assertIsNotNone(last['outcome'])


# ============================================================
# AC12: ANSI guard via TTY
# ============================================================

class TestColorGuard(unittest.TestCase):

    def test_color_no_ansi_when_not_tty(self):
        cli._json_mode = False
        # Simula stdout não-TTY
        with patch.object(sys.stdout, 'isatty', return_value=False):
            result = cli._color('hello', cli.GREEN)
        self.assertEqual(result, 'hello')
        self.assertNotIn('\033[', result)

    def test_color_no_ansi_when_json_mode(self):
        cli._json_mode = True
        with patch.object(sys.stdout, 'isatty', return_value=True):
            result = cli._color('hello', cli.GREEN)
        cli._json_mode = False
        self.assertEqual(result, 'hello')
        self.assertNotIn('\033[', result)

    def test_color_emits_ansi_when_tty_and_not_json(self):
        cli._json_mode = False
        with patch.object(sys.stdout, 'isatty', return_value=True):
            result = cli._color('hello', cli.GREEN)
        self.assertIn('\033[', result)
        self.assertIn('32', result)


if __name__ == '__main__':
    unittest.main()
