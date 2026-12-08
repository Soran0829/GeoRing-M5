package com.georing.m5

import android.app.Application
import com.georing.m5.data.GeoRingRepository
import org.osmdroid.config.Configuration

class GeoRingApplication : Application() {
    val repository: GeoRingRepository by lazy { GeoRingRepository(this) }

    override fun onCreate() {
        super.onCreate()
        Configuration.getInstance().userAgentValue = packageName
    }
}
