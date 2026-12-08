package com.georing.m5.data

import android.content.Context

class ConfigStore(context: Context) {
    private val prefs = context.getSharedPreferences("georing_prefs", Context.MODE_PRIVATE)

    fun load(): ServerConfig {
        val url = prefs.getString(KEY_SERVER_URL, "http://192.168.137.1:8000")
            ?: "http://192.168.137.1:8000"
        val token = prefs.getString(KEY_API_TOKEN, "") ?: ""
        return ServerConfig(serverUrl = url, apiToken = token)
    }

    fun save(config: ServerConfig) {
        prefs.edit()
            .putString(KEY_SERVER_URL, config.serverUrl.trim())
            .putString(KEY_API_TOKEN, config.apiToken.trim())
            .apply()
    }

    companion object {
        private const val KEY_SERVER_URL = "server_url"
        private const val KEY_API_TOKEN = "api_token"
    }
}
