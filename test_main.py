import functools
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import requests
from dnsimple import Client, DNSimpleException
from unittest.mock import Mock, patch, mock_open
import main as main_module
from main import DNSUpdater, load_or_initialize_config, main


class TestDNSUpdater:
    """Test suite for DNSUpdater class."""
    
    @pytest.fixture
    def sample_config(self):
        """Sample configuration for testing."""
        return {
            'account_id': 'test_account_123',
            'api_token': 'test_token_xyz',
            'update_frequency_seconds': 600,
            'ip_service_url': 'https://api.ipify.org',
            'zones': [
                {
                    'name': 'example.com',
                    'records': [
                        {'name': ''},
                        {'name': 'www'},
                        {'name': 'api'}
                    ]
                },
                {
                    'name': 'test.com',
                    'records': [
                        {'name': 'subdomain'}
                    ]
                }
            ]
        }
    
    @pytest.fixture
    def dns_updater(self, sample_config):
        """Create DNSUpdater instance for testing."""
        return DNSUpdater(sample_config)
    
    def test_init(self, sample_config):
        """Test DNSUpdater initialization."""
        updater = DNSUpdater(sample_config)
        assert updater.config == sample_config
        assert updater.current_public_ip is None
    
    def test_collect_pages_single_page(self, dns_updater):
        """Test collect_pages with a single page of results."""
        # Mock response with single page - current_page should match the page requested
        def mock_api_call(page):
            mock_response = Mock()
            mock_response.pagination.current_page = page
            mock_response.pagination.total_pages = 1
            mock_response.data = ['item1', 'item2', 'item3']
            return mock_response
        
        result = dns_updater.collect_pages(mock_api_call)
        
        assert result == ['item1', 'item2', 'item3']
    
    def test_collect_pages_multiple_pages(self, dns_updater):
        """Test collect_pages with multiple pages of results."""
        # Mock API call that returns different responses based on page number
        def mock_api_call(page):
            mock_response = Mock()
            mock_response.pagination.current_page = page
            mock_response.pagination.total_pages = 3
            
            if page == 1:
                mock_response.data = ['item1', 'item2']
            elif page == 2:
                mock_response.data = ['item3', 'item4']
            elif page == 3:
                mock_response.data = ['item5']
            else:
                mock_response.data = []
            
            return mock_response
        
        result = dns_updater.collect_pages(mock_api_call)
        
        assert result == ['item1', 'item2', 'item3', 'item4', 'item5']
    
    def test_collect_pages_api_exception(self, dns_updater):
        """Test collect_pages propagates errors instead of returning partial results."""
        mock_api_call = Mock(side_effect=Exception("API Error"))
        
        with pytest.raises(Exception, match="API Error"):
            dns_updater.collect_pages(mock_api_call)
        
        mock_api_call.assert_called_once_with(1)
    
    @patch('requests.get')
    def test_get_current_external_ip_success(self, mock_get, dns_updater):
        """Test successful IP address retrieval."""
        mock_response = Mock()
        mock_response.text = '203.0.113.42'
        mock_response.raise_for_status.return_value = None
        mock_get.return_value = mock_response
        
        ip = dns_updater.get_current_external_ip('https://api.ipify.org')
        
        assert ip == '203.0.113.42'
        mock_get.assert_called_once_with('https://api.ipify.org', timeout=main_module.REQUEST_TIMEOUT_SECONDS)
        mock_response.raise_for_status.assert_called_once()
    
    @patch('requests.get')
    def test_get_current_external_ip_http_error(self, mock_get, dns_updater):
        """Test IP address retrieval with HTTP error."""
        mock_get.side_effect = requests.RequestException("HTTP 500 Error")
        
        with pytest.raises(Exception, match="Failed to fetch public IP."):
            dns_updater.get_current_external_ip('https://api.ipify.org')
    
    @patch('requests.get')
    def test_get_current_external_ip_request_exception(self, mock_get, dns_updater):
        """Test IP address retrieval with request exception."""
        mock_response = Mock()
        mock_response.raise_for_status.side_effect = requests.RequestException("Request failed")
        mock_get.return_value = mock_response
        
        with pytest.raises(Exception, match="Failed to fetch public IP."):
            dns_updater.get_current_external_ip('https://api.ipify.org')
    
    def test_get_current_config_zone_found(self, dns_updater):
        """Test get_current_config_zone when zone is found."""
        result = dns_updater.get_current_config_zone('example.com')
        
        expected = {
            'name': 'example.com',
            'records': [
                {'name': ''},
                {'name': 'www'},
                {'name': 'api'}
            ]
        }
        assert result == expected
    
    def test_get_current_config_zone_not_found(self, dns_updater):
        """Test get_current_config_zone when zone is not found."""
        with pytest.raises(Exception, match="Expected exactly one zone configuration for nonexistent.com, found 0."):
            dns_updater.get_current_config_zone('nonexistent.com')
    
    def test_get_current_config_zone_multiple_found(self, dns_updater):
        """Test get_current_config_zone when multiple zones are found."""
        # Add duplicate zone to config
        dns_updater.config['zones'].append({
            'name': 'example.com',
            'records': [{'name': 'duplicate'}]
        })
        
        with pytest.raises(Exception, match="Expected exactly one zone configuration for example.com, found 2."):
            dns_updater.get_current_config_zone('example.com')
    
    @patch('main.Client')
    @patch.object(DNSUpdater, 'get_current_external_ip')
    def test_update_dns_records_no_ip_change(self, mock_get_ip, mock_client, dns_updater):
        """Test update_dns_records when IP hasn't changed."""
        dns_updater.current_public_ip = '203.0.113.42'
        mock_get_ip.return_value = '203.0.113.42'
        
        dns_updater.update_dns_records()
        
        mock_get_ip.assert_called_once_with('https://api.ipify.org')
        mock_client.assert_not_called()
    
    @patch('main.Client')
    @patch.object(DNSUpdater, 'get_current_external_ip')
    def test_update_dns_records_ip_changed(self, mock_get_ip, mock_client, dns_updater):
        """Test update_dns_records when IP has changed."""
        dns_updater.current_public_ip = '203.0.113.41'
        mock_get_ip.return_value = '203.0.113.42'
        
        # Mock DNSimple client and responses
        mock_client_instance = Mock()
        mock_client.return_value = mock_client_instance
        
        # Mock zones with proper pagination simulation
        mock_zone = Mock()
        mock_zone.name = 'example.com'
        
        def mock_list_zones(account_id, page=1):
            mock_response = Mock()
            mock_response.pagination.current_page = page
            mock_response.pagination.total_pages = 1
            mock_response.data = [mock_zone] if page == 1 else []
            return mock_response
        
        mock_client_instance.zones.list_zones.side_effect = mock_list_zones
        
        # Mock records with proper pagination simulation
        mock_record = Mock()
        mock_record.name = 'www'
        mock_record.type = 'A'
        mock_record.id = 'record_123'
        
        def mock_list_records(account_id, zone_name, page=1):
            mock_response = Mock()
            mock_response.pagination.current_page = page
            mock_response.pagination.total_pages = 1
            mock_response.data = [mock_record] if page == 1 else []
            return mock_response
        
        mock_client_instance.zones.list_records.side_effect = mock_list_records
        
        # Mock update response
        mock_update_response = Mock()
        mock_update_response.http_response.status_code = 200
        mock_client_instance.zones.update_record.return_value = mock_update_response
        
        dns_updater.update_dns_records()
        
        assert dns_updater.current_public_ip == '203.0.113.42'
        mock_client.assert_called_once_with(access_token='test_token_xyz')
        mock_client_instance.zones.update_record.assert_called_once()
    
    @patch('main.Client')
    @patch.object(DNSUpdater, 'get_current_external_ip')
    def test_update_dns_records_zone_not_configured(self, mock_get_ip, mock_client, dns_updater):
        """Test update_dns_records with unconfigured zone."""
        mock_get_ip.return_value = '203.0.113.42'
        
        # Mock DNSimple client
        mock_client_instance = Mock()
        mock_client.return_value = mock_client_instance
        
        # Mock zone that's not in configuration with proper pagination
        mock_zone = Mock()
        mock_zone.name = 'unconfigured.com'
        
        def mock_list_zones(account_id, page=1):
            mock_response = Mock()
            mock_response.pagination.current_page = page
            mock_response.pagination.total_pages = 1
            mock_response.data = [mock_zone] if page == 1 else []
            return mock_response
        
        mock_client_instance.zones.list_zones.side_effect = mock_list_zones
        
        dns_updater.update_dns_records()
        
        # Should not try to list records for unconfigured zone
        mock_client_instance.zones.list_records.assert_not_called()
    
    @patch('main.Client')
    @patch.object(DNSUpdater, 'get_current_external_ip')
    def test_update_dns_records_update_failure(self, mock_get_ip, mock_client, dns_updater):
        """Test update_dns_records when record update fails."""
        mock_get_ip.return_value = '203.0.113.42'
        
        # Mock DNSimple client
        mock_client_instance = Mock()
        mock_client.return_value = mock_client_instance
        
        # Mock zones with proper pagination
        mock_zone = Mock()
        mock_zone.name = 'example.com'
        
        def mock_list_zones(account_id, page=1):
            mock_response = Mock()
            mock_response.pagination.current_page = page
            mock_response.pagination.total_pages = 1
            mock_response.data = [mock_zone] if page == 1 else []
            return mock_response
        
        mock_client_instance.zones.list_zones.side_effect = mock_list_zones
        
        # Mock records with proper pagination
        mock_record = Mock()
        mock_record.name = 'www'
        mock_record.type = 'A'
        mock_record.id = 'record_123'
        
        def mock_list_records(account_id, zone_name, page=1):
            mock_response = Mock()
            mock_response.pagination.current_page = page
            mock_response.pagination.total_pages = 1
            mock_response.data = [mock_record] if page == 1 else []
            return mock_response
        
        mock_client_instance.zones.list_records.side_effect = mock_list_records
        
        # The real client raises on error statuses rather than returning them
        mock_client_instance.zones.update_record.side_effect = DNSimpleException(message='Validation failed')
        
        dns_updater.update_dns_records()
        
        mock_client_instance.zones.update_record.assert_called_once()
        assert dns_updater.current_public_ip is None


class FakeDNSimple:
    """Local HTTP server standing in for DNSimple and the public IP service."""

    RECORD_PAGES = {
        '1': [{'id': 10, 'type': 'A', 'name': ''}, {'id': 11, 'type': 'MX', 'name': ''}],
        '2': [{'id': 12, 'type': 'A', 'name': 'www'}, {'id': 13, 'type': 'A', 'name': 'unmanaged'}],
    }

    def __init__(self):
        self.public_ip = '203.0.113.42'
        self.requests = []
        self.updates = []
        self.failures = []
        self.delay = 0
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def handle_request(self):
                body = self.rfile.read(int(self.headers.get('Content-Length') or 0))
                status, headers, payload = fake.respond(self.command, self.path, self.headers, body)
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.send_header('Content-Length', str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            do_GET = do_PATCH = handle_request

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.url = f'http://127.0.0.1:{self.server.server_port}'
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()

    def fail(self, method, path_part, status, times=1, headers=None):
        self.failures.append({'method': method, 'path_part': path_part, 'status': status,
                              'times': times, 'headers': headers or {}})

    def respond(self, method, path, headers, body):
        if path == '/ip':
            return 200, {}, self.public_ip.encode()

        self.requests.append((method, path, headers['Authorization'], time.monotonic()))
        time.sleep(self.delay)
        rate_limit = {'X-RateLimit-Limit': '2400', 'X-RateLimit-Remaining': '2399', 'X-RateLimit-Reset': '1'}

        for failure in self.failures:
            if failure['times'] and failure['method'] == method and failure['path_part'] in path:
                failure['times'] -= 1
                return failure['status'], {**rate_limit, **failure['headers']}, b'{"message": "error"}'

        if method == 'PATCH':
            self.updates.append((path, json.loads(body)))
            payload = {'data': {'id': 1}}
        elif '/records' in path:
            page = '2' if 'page=2' in path else '1'
            payload = {'data': self.RECORD_PAGES[page], 'pagination': {'total_pages': 2}}
        else:
            payload = {'data': [{'id': 1, 'name': 'example.com'}], 'pagination': {'total_pages': 1}}
        return 200, rate_limit, json.dumps(payload).encode()


class TestDNSimpleIntegration:
    """Runs the updater through the real dnsimple client, faking only the server."""

    EXPECTED_UPDATES = [
        ('/v2/1/zones/example.com/records/10', {'content': '203.0.113.42'}),
        ('/v2/1/zones/example.com/records/12', {'content': '203.0.113.42'}),
    ]

    @pytest.fixture
    def api(self, monkeypatch):
        fake = FakeDNSimple()
        monkeypatch.setenv('NO_PROXY', '127.0.0.1')
        monkeypatch.setenv('no_proxy', '127.0.0.1')
        monkeypatch.setattr(main_module, 'Client', functools.partial(Client, base_url=fake.url))
        monkeypatch.setattr(main_module, 'RETRY_BACKOFF_FACTOR', 0)
        yield fake
        fake.server.shutdown()
        fake.server.server_close()

    @pytest.fixture
    def updater(self, api):
        return DNSUpdater({
            'account_id': 1,
            'api_token': 'token',
            'ip_service_url': f'{api.url}/ip',
            'zones': [{'name': 'example.com', 'records': [{'name': ''}, {'name': 'www'}]}],
        })

    def test_updates_only_configured_a_records(self, api, updater):
        updater.update_dns_records()

        assert api.updates == self.EXPECTED_UPDATES
        assert {request[2] for request in api.requests} == {'Bearer token'}
        assert updater.current_public_ip == '203.0.113.42'

    def test_successful_update_is_not_repeated(self, api, updater):
        updater.update_dns_records()
        updater.update_dns_records()

        assert api.updates == self.EXPECTED_UPDATES

    @pytest.mark.parametrize('status', [429, 500, 502, 503, 504])
    @pytest.mark.parametrize('method, path_part', [('GET', '/zones?'), ('GET', '/records'), ('PATCH', '/records/10')])
    def test_transient_error_is_retried_immediately(self, api, updater, method, path_part, status):
        api.fail(method, path_part, status, times=2)

        updater.update_dns_records()

        assert api.updates == self.EXPECTED_UPDATES
        assert updater.current_public_ip == '203.0.113.42'

    def test_retry_after_header_is_honoured(self, api, updater):
        api.fail('PATCH', '/records/10', 429, headers={'Retry-After': '1'})

        updater.update_dns_records()

        first, second = [request[3] for request in api.requests if request[1].endswith('/records/10')]
        assert second - first >= 1

    def test_client_error_is_not_retried_immediately(self, api, updater):
        api.fail('PATCH', '/records/10', 400)

        updater.update_dns_records()

        assert len([request for request in api.requests if request[1].endswith('/records/10')]) == 1
        assert api.updates == self.EXPECTED_UPDATES[1:]

    @pytest.mark.parametrize('method, path_part', [('GET', '/records'), ('GET', 'page=2'), ('PATCH', '/records/10')])
    def test_failed_update_is_retried_next_cycle(self, api, updater, method, path_part):
        api.fail(method, path_part, 503, times=main_module.MAX_RETRIES + 1)

        updater.update_dns_records()
        assert updater.current_public_ip is None

        api.updates.clear()
        updater.update_dns_records()
        assert api.updates == self.EXPECTED_UPDATES
        assert updater.current_public_ip == '203.0.113.42'

    def test_failed_zone_listing_is_retried_next_cycle(self, api, updater):
        api.fail('GET', '/zones?', 503, times=main_module.MAX_RETRIES + 1)

        with pytest.raises(DNSimpleException):
            updater.update_dns_records()

        updater.update_dns_records()
        assert api.updates == self.EXPECTED_UPDATES

    def test_stalled_request_times_out(self, api, updater, monkeypatch):
        monkeypatch.setattr(main_module, 'REQUEST_TIMEOUT_SECONDS', 0.1)
        monkeypatch.setattr(main_module, 'MAX_RETRIES', 0)
        api.delay = 0.5

        with pytest.raises(requests.RequestException):
            updater.update_dns_records()


class TestLoadOrInitializeConfig:
    """Test suite for load_or_initialize_config function."""
    
    @patch('os.path.exists')
    @patch('builtins.open', new_callable=mock_open, read_data='account_id: test\napi_token: token')
    @patch('yaml.safe_load')
    def test_load_existing_config(self, mock_yaml_load, mock_file, mock_exists):
        """Test loading existing configuration file."""
        mock_exists.return_value = True
        expected_config = {'account_id': 'test', 'api_token': 'token'}
        mock_yaml_load.return_value = expected_config
        
        result = load_or_initialize_config()
        
        assert result == expected_config
        mock_exists.assert_called_once_with('/config/config.yml')
        mock_file.assert_called_once_with('/config/config.yml', 'r')
        mock_yaml_load.assert_called_once()
    
    @patch('os.path.exists')
    @patch('shutil.copy')
    @patch('builtins.open', new_callable=mock_open, read_data='example config content')
    @patch('builtins.print')
    def test_initialize_config_from_example(self, mock_print, mock_file, mock_copy, mock_exists):
        """Test initializing config from example when config doesn't exist."""
        mock_exists.return_value = False
        
        with pytest.raises(SystemExit, match="Please configure config.yml in /config directory and restart the script."):
            load_or_initialize_config()
        
        mock_exists.assert_called_once_with('/config/config.yml')
        mock_copy.assert_called_once_with('example_config.yml', '/config/config.yml')
        mock_file.assert_called_once_with('example_config.yml', 'r')
        mock_print.assert_called()


class TestMain:
    """Test suite for main function."""
    
    @patch('main.load_or_initialize_config')
    @patch('main.DNSUpdater')
    @patch('time.sleep')
    def test_main_normal_execution(self, mock_sleep, mock_dns_updater_class, mock_load_config):
        """Test main function normal execution."""
        mock_config = {'update_frequency_seconds': 600}
        mock_load_config.return_value = mock_config
        
        mock_updater_instance = Mock()
        mock_dns_updater_class.return_value = mock_updater_instance
        
        # Mock sleep to raise KeyboardInterrupt after first iteration
        mock_sleep.side_effect = KeyboardInterrupt()
        
        main()
        
        mock_load_config.assert_called_once()
        mock_dns_updater_class.assert_called_once_with(mock_config)
        mock_updater_instance.update_dns_records.assert_called_once()
        mock_sleep.assert_called_once_with(600)
    
    @patch('main.load_or_initialize_config')
    @patch('main.DNSUpdater')
    @patch('time.sleep')
    def test_main_keyboard_interrupt(self, mock_sleep, mock_dns_updater_class, mock_load_config):
        """Test main function handles KeyboardInterrupt gracefully."""
        mock_config = {'update_frequency_seconds': 300}
        mock_load_config.return_value = mock_config
        
        mock_updater_instance = Mock()
        mock_dns_updater_class.return_value = mock_updater_instance
        
        # Simulate KeyboardInterrupt during first update
        mock_updater_instance.update_dns_records.side_effect = KeyboardInterrupt()
        
        main()
        
        mock_load_config.assert_called_once()
        mock_dns_updater_class.assert_called_once_with(mock_config)
        mock_updater_instance.update_dns_records.assert_called_once()
        mock_sleep.assert_not_called()
    
    @patch('main.load_or_initialize_config')
    @patch('main.DNSUpdater')
    @patch('time.sleep')
    def test_main_survives_failed_update(self, mock_sleep, mock_dns_updater_class, mock_load_config):
        """Test main function keeps running after an update raises."""
        mock_load_config.return_value = {'update_frequency_seconds': 600}
        mock_updater_instance = mock_dns_updater_class.return_value
        mock_updater_instance.update_dns_records.side_effect = [Exception('Failed to fetch public IP.'), None]
        mock_sleep.side_effect = [None, KeyboardInterrupt()]
        
        main()
        
        assert mock_updater_instance.update_dns_records.call_count == 2
    
    @patch('main.load_or_initialize_config')
    def test_main_config_load_failure(self, mock_load_config):
        """Test main function when config loading fails."""
        mock_load_config.side_effect = SystemExit("Config error")
        
        with pytest.raises(SystemExit, match="Config error"):
            main()
        
        mock_load_config.assert_called_once()


if __name__ == '__main__':
    pytest.main([__file__])