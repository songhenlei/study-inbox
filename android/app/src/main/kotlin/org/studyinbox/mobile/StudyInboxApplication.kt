package org.studyinbox.mobile

import android.app.Application
import android.webkit.CookieManager
import androidx.work.Constraints
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import org.studyinbox.mobile.sync.LocalSyncWorker
import java.util.concurrent.TimeUnit

class StudyInboxApplication : Application() {
    override fun onCreate() {
        super.onCreate()
        runCatching { CookieManager.getInstance().setAcceptCookie(true) }
        runCatching {
            val request = PeriodicWorkRequestBuilder<LocalSyncWorker>(15, TimeUnit.MINUTES)
                .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
                .build()
            WorkManager.getInstance(this).enqueueUniquePeriodicWork(
                "study-inbox-local-sync",
                ExistingPeriodicWorkPolicy.KEEP,
                request,
            )
        }
    }
}
