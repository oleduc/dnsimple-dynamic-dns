import pytest
import os
import shutil
import yaml
import requests
from unittest.mock import Mock, patch, mock_open, MagicMock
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
        """Test collect_pages when API call raises an exception."""
        mock_api_call = Mock(side_effect=Exception("API Error"))
        
        result = dns_updater.collect_pages(mock_api_call)
        
        assert result == []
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
        mock_get.assert_called_once_with('https://api.ipify.org')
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
        
        # Mock failed update response
        mock_update_response = Mock()
        mock_update_response.http_response.status_code = 400
        mock_client_instance.zones.update_record.return_value = mock_update_response
        
        dns_updater.update_dns_records()
        
        mock_client_instance.zones.update_record.assert_called_once()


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
    def test_main_config_load_failure(self, mock_load_config):
        """Test main function when config loading fails."""
        mock_load_config.side_effect = SystemExit("Config error")
        
        with pytest.raises(SystemExit, match="Config error"):
            main()
        
        mock_load_config.assert_called_once()


if __name__ == '__main__':
    pytest.main([__file__])