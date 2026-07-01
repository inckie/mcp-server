import time
from mcp_host.host import MCPHost

def test_pending_plugin_state():
    host = MCPHost(version="1.0.0")
    config = {"url": "http://localhost:9999"}
    
    # Verify initial pending state
    host.record_pending_plugin("pending-srv", config)
    assert host.is_plugin_pending("pending-srv")
    assert not host.is_plugin_broken("pending-srv")
    assert "pending-srv" in host.get_all_registered_plugins()
    assert "Connecting (pending)" in host.get_plugin_description("pending-srv")

    # Verify removing pending plugin
    host.remove_pending_plugin("pending-srv")
    assert not host.is_plugin_pending("pending-srv")
    assert "pending-srv" not in host.get_all_registered_plugins()

def test_async_connect_flow(monkeypatch):
    host = MCPHost(version="1.0.0")
    config = {"url": "http://localhost:9999"}
    
    # Mock retry_connect_server to simulate success after delay
    def mock_retry(h, n, c):
        time.sleep(0.1) # Simulate connection time
        # We don't need to actually register, just return success
        return True
        
    monkeypatch.setattr("mcp_host.mcp_client.retry_connect_server", mock_retry)
    
    # Load using async_connect
    from mcp_host.mcp_client import load_external_mcp_servers
    import json
    
    # We can mock the json load to avoid writing a file
    def mock_json_load(f):
        return {"mcpServers": {"async-srv": config}}
        
    monkeypatch.setattr(json, "load", mock_json_load)
    # We still need a valid path that can be opened, let's just mock 'open'
    from unittest.mock import mock_open
    monkeypatch.setattr("builtins.open", mock_open(read_data="{}"))
    
    load_external_mcp_servers(host, "dummy_path", async_connect=True)
    
    # Should immediately be pending
    assert host.is_plugin_pending("async-srv")
    
    # Wait for thread to finish
    time.sleep(0.3)
    
    # Should not be pending anymore, and success means not broken
    assert not host.is_plugin_pending("async-srv")
    assert not host.is_plugin_broken("async-srv")

def test_async_connect_failure_flow(monkeypatch):
    host = MCPHost(version="1.0.0")
    config = {"url": "http://localhost:9999"}
    
    def mock_retry_fail(h, n, c):
        time.sleep(0.1)
        return False
        
    monkeypatch.setattr("mcp_host.mcp_client.retry_connect_server", mock_retry_fail)
    
    from mcp_host.mcp_client import load_external_mcp_servers
    import json
    def mock_json_load(f):
        return {"mcpServers": {"fail-srv": config}}
    monkeypatch.setattr(json, "load", mock_json_load)
    from unittest.mock import mock_open
    monkeypatch.setattr("builtins.open", mock_open(read_data="{}"))
    
    load_external_mcp_servers(host, "dummy_path", async_connect=True)
    
    assert host.is_plugin_pending("fail-srv")
    time.sleep(0.3)
    
    assert not host.is_plugin_pending("fail-srv")
    assert host.is_plugin_broken("fail-srv")
