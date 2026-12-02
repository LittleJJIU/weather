import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[4]
RUNTIME_SCRIPT = PROJECT_ROOT / 'deploy/scripts/weather-runtime.sh'


class WeatherRuntimeTest(unittest.TestCase):
    def runtime(self, root, command, **variables):
        env = dict(os.environ, WEATHER_PYTHON=sys.executable)
        for key in ('WEATHER_API_PORT', 'INFERENCE_SERVER_URL', 'INFERENCE_PORT'):
            env.pop(key, None)
        env.update(variables)
        return subprocess.run(
            ['bash', '-c', 'source "$1"\nPROJECT_ROOT="$2"\n'+command,
             'weather-runtime-test', str(RUNTIME_SCRIPT), str(root)],
            env=env, capture_output=True, text=True, timeout=10,
        )

    def test_default_ports(self):
        with tempfile.TemporaryDirectory() as root:
            result = self.runtime(root, 'load_weather_runtime || exit 1\nprintf "%s %s" "$WEATHER_API_PORT" "$INFERENCE_PORT"')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, '8002 8000')

    def test_custom_ports_from_backend_env(self):
        with tempfile.TemporaryDirectory() as root:
            backend = Path(root) / 'backend/weather-api'
            backend.mkdir(parents=True)
            (backend / '.env').write_text('WEATHER_API_PORT=18002\nINFERENCE_SERVER_URL=http://127.0.0.1:8010\n')
            result = self.runtime(root, 'load_weather_runtime || exit 1\nprintf "%s %s" "$WEATHER_API_PORT" "$INFERENCE_PORT"')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, '18002 8010')

    def test_invalid_api_port_is_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            for port in ('0', '65536', 'not-a-port'):
                with self.subTest(port=port):
                    result = self.runtime(root, 'load_weather_runtime', WEATHER_API_PORT=port)
                    self.assertNotEqual(result.returncode, 0)

    def check_identity(self, document):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(document).encode())

            def log_message(self, *_):
                pass

        server = HTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as root:
                return self.runtime(root, 'weather_check_api_health', WEATHER_API_PORT=str(server.server_port))
        finally:
            server.shutdown()
            thread.join()
            server.server_close()

    def test_weather_api_identity_is_accepted(self):
        result = self.check_identity({'info': {'title': 'MetaWebSystem API'}, 'paths': {'/api/v1/auth/me': {}}})
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_another_service_on_api_port_is_rejected(self):
        result = self.check_identity({'info': {'title': 'LocateAnything'}, 'paths': {'/v1/health': {}}})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('not serving the Weather API', result.stderr)


if __name__ == '__main__':
    unittest.main()
