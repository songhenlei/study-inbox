package org.studyinbox.mobile.data

import android.content.ContentValues
import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import org.studyinbox.mobile.core.StudyTask
import org.studyinbox.mobile.core.local.FlagRow
import org.studyinbox.mobile.core.local.PendingOp
import org.studyinbox.mobile.core.local.TaskPersistence
import org.studyinbox.mobile.core.local.TaskTables

/** 不引入 Room。字段与电脑 `FIELDS` 一致。 */
class SqliteTaskPersistence(context: Context) : TaskPersistence {
    private val db = Helper.instance(context).writableDatabase

    override fun load(): TaskTables {
        val tables = TaskTables()
        db.query("tasks", null, null, null, null, null, "id").use { cursor ->
            while (cursor.moveToNext()) {
                tables.tasks += StudyTask(
                    id = cursor.str("id").orEmpty(),
                    source = cursor.str("source").orEmpty(),
                    nativeId = cursor.str("native_id"),
                    type = cursor.str("type").orEmpty(),
                    title = cursor.str("title").orEmpty(),
                    course = cursor.str("course"),
                    startAt = cursor.str("start_at"),
                    dueAt = cursor.str("due_at"),
                    dueDateHint = cursor.str("due_date_hint"),
                    status = cursor.str("status").orEmpty(),
                    url = cursor.str("url"),
                    urlKind = cursor.str("url_kind"),
                    sourceState = cursor.str("source_state"),
                    lastSyncedAt = cursor.str("last_synced_at"),
                    confirmedAt = cursor.str("confirmed_at"),
                    createdAt = cursor.str("created_at"),
                    updatedAt = cursor.str("updated_at"),
                )
            }
        }
        db.query("ignored", null, null, null, null, null, "created_at DESC").use { cursor ->
            while (cursor.moveToNext()) {
                tables.ignored += FlagRow(cursor.str("kind").orEmpty(), cursor.str("ref").orEmpty(), cursor.str("created_at"))
            }
        }
        db.query("deleted", null, null, null, null, null, null).use { cursor ->
            while (cursor.moveToNext()) {
                tables.deleted += FlagRow(cursor.str("kind").orEmpty(), cursor.str("ref").orEmpty(), cursor.str("created_at"))
            }
        }
        db.query("meta", null, null, null, null, null, null).use { cursor ->
            while (cursor.moveToNext()) {
                val key = cursor.str("key") ?: continue
                tables.meta[key] = cursor.str("value").orEmpty()
            }
        }
        db.query("pending_ops", null, null, null, null, null, "seq ASC").use { cursor ->
            while (cursor.moveToNext()) {
                tables.ops += PendingOp(
                    seq = cursor.getLong(cursor.getColumnIndexOrThrow("seq")),
                    platform = cursor.str("platform").orEmpty(),
                    op = cursor.str("op").orEmpty(),
                    taskId = cursor.str("task_id").orEmpty(),
                    status = cursor.str("status"),
                    createdAt = cursor.str("created_at").orEmpty(),
                )
            }
        }
        return tables
    }

    override fun save(tables: TaskTables) {
        db.beginTransaction()
        try {
            db.delete("tasks", null, null)
            db.delete("ignored", null, null)
            db.delete("deleted", null, null)
            db.delete("meta", null, null)
            db.delete("pending_ops", null, null)
            for (task in tables.tasks) {
                db.insertOrThrow("tasks", null, ContentValues().apply {
                    put("id", task.id)
                    put("source", task.source)
                    put("native_id", task.nativeId)
                    put("type", task.type)
                    put("title", task.title)
                    put("course", task.course)
                    put("start_at", task.startAt)
                    put("due_at", task.dueAt)
                    put("due_date_hint", task.dueDateHint)
                    put("status", task.status)
                    put("url", task.url)
                    put("url_kind", task.urlKind)
                    put("source_state", task.sourceState)
                    put("last_synced_at", task.lastSyncedAt)
                    put("confirmed_at", task.confirmedAt)
                    put("created_at", task.createdAt)
                    put("updated_at", task.updatedAt)
                })
            }
            for (row in tables.ignored) insertFlag("ignored", row)
            for (row in tables.deleted) insertFlag("deleted", row)
            for ((key, value) in tables.meta) {
                db.insertOrThrow("meta", null, ContentValues().apply {
                    put("key", key)
                    put("value", value)
                })
            }
            for (op in tables.ops) {
                db.insertOrThrow("pending_ops", null, ContentValues().apply {
                    put("seq", op.seq)
                    put("platform", op.platform)
                    put("op", op.op)
                    put("task_id", op.taskId)
                    put("status", op.status)
                    put("created_at", op.createdAt)
                })
            }
            db.setTransactionSuccessful()
        } finally {
            db.endTransaction()
        }
    }

    private fun insertFlag(table: String, row: FlagRow) {
        db.insertOrThrow(table, null, ContentValues().apply {
            put("kind", row.kind)
            put("ref", row.ref)
            put("created_at", row.createdAt)
        })
    }

    private fun android.database.Cursor.str(column: String): String? {
        val index = getColumnIndexOrThrow(column)
        return if (isNull(index)) null else getString(index)
    }

    private class Helper private constructor(context: Context) : SQLiteOpenHelper(context, "study_inbox.db", null, 1) {
        override fun onCreate(db: SQLiteDatabase) {
            db.execSQL(
                """CREATE TABLE tasks (
                    id TEXT PRIMARY KEY,
                    source TEXT NOT NULL,
                    native_id TEXT,
                    type TEXT NOT NULL,
                    title TEXT NOT NULL,
                    course TEXT,
                    start_at TEXT,
                    due_at TEXT,
                    due_date_hint TEXT,
                    status TEXT NOT NULL,
                    url TEXT,
                    url_kind TEXT,
                    source_state TEXT,
                    last_synced_at TEXT,
                    confirmed_at TEXT,
                    created_at TEXT,
                    updated_at TEXT
                )""",
            )
            db.execSQL("CREATE TABLE ignored (kind TEXT NOT NULL, ref TEXT NOT NULL, created_at TEXT, PRIMARY KEY(kind, ref))")
            db.execSQL("CREATE TABLE deleted (kind TEXT NOT NULL, ref TEXT NOT NULL, created_at TEXT, PRIMARY KEY(kind, ref))")
            db.execSQL("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execSQL(
                """CREATE TABLE pending_ops (
                    seq INTEGER PRIMARY KEY,
                    platform TEXT NOT NULL,
                    op TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    status TEXT,
                    created_at TEXT NOT NULL
                )""",
            )
        }

        override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) = Unit

        companion object {
            @Volatile private var helper: Helper? = null

            fun instance(context: Context): Helper = helper ?: synchronized(this) {
                helper ?: Helper(context.applicationContext).also { helper = it }
            }
        }
    }
}
