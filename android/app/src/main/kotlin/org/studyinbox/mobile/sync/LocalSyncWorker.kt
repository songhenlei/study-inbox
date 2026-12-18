package org.studyinbox.mobile.sync

import android.content.Context
import androidx.work.CoroutineWorker
import androidx.work.WorkerParameters
import kotlinx.coroutines.CancellationException

/** 至少 15 分钟一次。电脑不在线时只更新本地库，失败留给下次。 */
class LocalSyncWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result = try {
        PhoneRuntime(applicationContext).model.syncAll(announceEmpty = false)
        Result.success()
    } catch (error: CancellationException) {
        throw error
    } catch (error: Exception) {
        Result.retry()
    }
}
