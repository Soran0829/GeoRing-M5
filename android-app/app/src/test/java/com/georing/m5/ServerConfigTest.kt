package com.georing.m5

import com.georing.m5.data.ServerConfig
import org.junit.Assert.assertEquals
import org.junit.Test

class ServerConfigTest {

    @Test
    fun buildsSecureWebSocketUrlWithToken() {
        val cfg = ServerConfig(
            serverUrl = "https://demo.trycloudflare.com/",
            apiToken = "my-secret-123"
        )
        assertEquals("https://demo.trycloudflare.com", cfg.normalizedHttpBase())
        assertEquals(
            "wss://demo.trycloudflare.com/ws/ui?token=my-secret-123",
            cfg.buildWebSocketUrl()
        )
    }

    @Test
    fun buildsLocalWsUrlWithoutToken() {
        val cfg = ServerConfig(
            serverUrl = "http://192.168.137.1:8000",
            apiToken = ""
        )
        assertEquals("ws://192.168.137.1:8000/ws/ui", cfg.buildWebSocketUrl())
    }
}
