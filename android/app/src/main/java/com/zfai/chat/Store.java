package com.zfai.chat;

import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import android.database.sqlite.SQLiteOpenHelper;

import java.util.ArrayList;
import java.util.List;

/** 本地持久化：角色、消息、记忆。全部落在手机里，不依赖电脑。 */
public class Store extends SQLiteOpenHelper {

    private static final String DB = "zfai.db";
    private static final int VERSION = 2;
    private final Context context;

    public static class Character {
        public long id;
        public String name = "";
        public String tagline = "";
        public String persona = "";
        public String greeting = "";
        /** M5-TTS 音色；空表示用默认音色。 */
        public String voice = "";
        public long createdAt;
    }

    public static class Message {
        public long id;
        public long characterId;
        public String role = "assistant"; // user / assistant
        public String content = "";
        /** 本地图片文件的绝对路径；空表示纯文字。 */
        public String imagePath = "";
        public long createdAt;
        public boolean error;
    }

    public static class Memory {
        public long id;
        public long characterId;
        public String content = "";
        public long createdAt;
    }

    public Store(Context context) {
        super(context, DB, null, VERSION);
        this.context = context.getApplicationContext();
    }

    @Override
    public void onCreate(SQLiteDatabase db) {
        db.execSQL("CREATE TABLE characters(" +
                "id INTEGER PRIMARY KEY AUTOINCREMENT," +
                "name TEXT NOT NULL," +
                "tagline TEXT," +
                "persona TEXT," +
                "greeting TEXT," +
                "voice TEXT," +
                "created_at INTEGER)");
        db.execSQL("CREATE TABLE messages(" +
                "id INTEGER PRIMARY KEY AUTOINCREMENT," +
                "character_id INTEGER NOT NULL," +
                "role TEXT NOT NULL," +
                "content TEXT," +
                "image_path TEXT," +
                "created_at INTEGER," +
                "error INTEGER DEFAULT 0)");
        db.execSQL("CREATE INDEX idx_msg_char ON messages(character_id, id)");
        db.execSQL("CREATE TABLE memories(" +
                "id INTEGER PRIMARY KEY AUTOINCREMENT," +
                "character_id INTEGER NOT NULL," +
                "content TEXT," +
                "created_at INTEGER)");
    }

    @Override
    public void onUpgrade(SQLiteDatabase db, int oldVersion, int newVersion) {
        if (oldVersion < 2) {
            addColumn(db, "characters", "voice", "TEXT");
            addColumn(db, "messages", "image_path", "TEXT");
        }
    }

    private static void addColumn(SQLiteDatabase db, String table, String column, String type) {
        try {
            db.execSQL("ALTER TABLE " + table + " ADD COLUMN " + column + " " + type);
        } catch (Exception ignored) {
            // 列已存在或旧库异常：继续用现有结构，不让升级直接崩
        }
    }

    // ------------------------------------------------------------------
    // 角色
    // ------------------------------------------------------------------
    public List<Character> characters() {
        List<Character> out = new ArrayList<>();
        Cursor c = getReadableDatabase().rawQuery(
                "SELECT id, name, tagline, persona, greeting, voice, created_at FROM characters ORDER BY id", null);
        try {
            while (c.moveToNext()) {
                Character ch = new Character();
                ch.id = c.getLong(0);
                ch.name = safe(c.getString(1));
                ch.tagline = safe(c.getString(2));
                ch.persona = safe(c.getString(3));
                ch.greeting = safe(c.getString(4));
                ch.voice = safe(c.getString(5));
                ch.createdAt = c.getLong(6);
                out.add(ch);
            }
        } finally {
            c.close();
        }
        return out;
    }

    public Character character(long id) {
        Cursor c = getReadableDatabase().rawQuery(
                "SELECT id, name, tagline, persona, greeting, voice, created_at FROM characters WHERE id=?",
                new String[]{String.valueOf(id)});
        try {
            if (c.moveToNext()) {
                Character ch = new Character();
                ch.id = c.getLong(0);
                ch.name = safe(c.getString(1));
                ch.tagline = safe(c.getString(2));
                ch.persona = safe(c.getString(3));
                ch.greeting = safe(c.getString(4));
                ch.voice = safe(c.getString(5));
                ch.createdAt = c.getLong(6);
                return ch;
            }
        } finally {
            c.close();
        }
        return null;
    }

    public long insertCharacter(Character ch) {
        ContentValues v = new ContentValues();
        v.put("name", ch.name);
        v.put("tagline", ch.tagline);
        v.put("persona", ch.persona);
        v.put("greeting", ch.greeting);
        v.put("voice", ch.voice);
        v.put("created_at", System.currentTimeMillis());
        return getWritableDatabase().insert("characters", null, v);
    }

    public void updateCharacter(Character ch) {
        ContentValues v = new ContentValues();
        v.put("name", ch.name);
        v.put("tagline", ch.tagline);
        v.put("persona", ch.persona);
        v.put("greeting", ch.greeting);
        v.put("voice", ch.voice);
        getWritableDatabase().update("characters", v, "id=?",
                new String[]{String.valueOf(ch.id)});
    }

    public void deleteCharacter(long id) {
        SQLiteDatabase db = getWritableDatabase();
        deleteImages(db, "character_id=?", new String[]{String.valueOf(id)});
        db.delete("messages", "character_id=?", new String[]{String.valueOf(id)});
        db.delete("memories", "character_id=?", new String[]{String.valueOf(id)});
        db.delete("characters", "id=?", new String[]{String.valueOf(id)});
    }

    // ------------------------------------------------------------------
    // 消息
    // ------------------------------------------------------------------
    public List<Message> messages(long characterId, int limit) {
        List<Message> out = new ArrayList<>();
        String sql = limit > 0
                ? "SELECT id, character_id, role, content, image_path, created_at, error FROM messages " +
                  "WHERE character_id=? ORDER BY id DESC LIMIT " + limit
                : "SELECT id, character_id, role, content, image_path, created_at, error FROM messages " +
                  "WHERE character_id=? ORDER BY id";
        Cursor c = getReadableDatabase().rawQuery(sql, new String[]{String.valueOf(characterId)});
        try {
            while (c.moveToNext()) out.add(readMessage(c));
        } finally {
            c.close();
        }
        if (limit > 0) java.util.Collections.reverse(out);
        return out;
    }

    /** 取 id 小于 beforeId 的上一页，仍按时间正序返回。 */
    public List<Message> messagesBefore(long characterId, long beforeId, int limit) {
        List<Message> out = new ArrayList<>();
        Cursor c = getReadableDatabase().rawQuery(
                "SELECT id, character_id, role, content, image_path, created_at, error FROM messages " +
                        "WHERE character_id=? AND id<? ORDER BY id DESC LIMIT " + Math.max(1, limit),
                new String[]{String.valueOf(characterId), String.valueOf(beforeId)});
        try {
            while (c.moveToNext()) out.add(readMessage(c));
        } finally {
            c.close();
        }
        java.util.Collections.reverse(out);
        return out;
    }

    public boolean hasOlder(long characterId, long beforeId) {
        Cursor c = getReadableDatabase().rawQuery(
                "SELECT 1 FROM messages WHERE character_id=? AND id<? LIMIT 1",
                new String[]{String.valueOf(characterId), String.valueOf(beforeId)});
        try {
            return c.moveToNext();
        } finally {
            c.close();
        }
    }

    private static Message readMessage(Cursor c) {
        Message m = new Message();
        m.id = c.getLong(0);
        m.characterId = c.getLong(1);
        m.role = safe(c.getString(2));
        m.content = safe(c.getString(3));
        m.imagePath = safe(c.getString(4));
        m.createdAt = c.getLong(5);
        m.error = c.getInt(6) != 0;
        return m;
    }

    public long insertMessage(Message m) {
        ContentValues v = new ContentValues();
        long now = System.currentTimeMillis();
        v.put("character_id", m.characterId);
        v.put("role", m.role);
        v.put("content", m.content);
        v.put("image_path", m.imagePath);
        v.put("created_at", now);
        v.put("error", m.error ? 1 : 0);
        long id = getWritableDatabase().insert("messages", null, v);
        m.id = id;
        m.createdAt = now;
        return id;
    }

    public void updateMessage(long id, String content, boolean error) {
        ContentValues v = new ContentValues();
        v.put("content", content);
        v.put("error", error ? 1 : 0);
        getWritableDatabase().update("messages", v, "id=?", new String[]{String.valueOf(id)});
    }

    public void deleteMessage(long id) {
        SQLiteDatabase db = getWritableDatabase();
        deleteImages(db, "id=?", new String[]{String.valueOf(id)});
        db.delete("messages", "id=?", new String[]{String.valueOf(id)});
    }

    public void clearMessages(long characterId) {
        SQLiteDatabase db = getWritableDatabase();
        deleteImages(db, "character_id=?", new String[]{String.valueOf(characterId)});
        db.delete("messages", "character_id=?", new String[]{String.valueOf(characterId)});
    }

    /** 删除消息前先清理它引用的本地图片，避免长期堆积。 */
    private void deleteImages(SQLiteDatabase db, String where, String[] args) {
        Cursor c = db.rawQuery(
                "SELECT image_path FROM messages WHERE image_path IS NOT NULL AND image_path<>'' " +
                        (where == null ? "" : "AND " + where), args);
        try {
            while (c.moveToNext()) ImageStore.delete(context, c.getString(0));
        } finally {
            c.close();
        }
    }

    // ------------------------------------------------------------------
    // 记忆
    // ------------------------------------------------------------------
    public List<Memory> memories(long characterId) {
        List<Memory> out = new ArrayList<>();
        Cursor c = getReadableDatabase().rawQuery(
                "SELECT id, character_id, content, created_at FROM memories WHERE character_id=? ORDER BY id",
                new String[]{String.valueOf(characterId)});
        try {
            while (c.moveToNext()) {
                Memory m = new Memory();
                m.id = c.getLong(0);
                m.characterId = c.getLong(1);
                m.content = safe(c.getString(2));
                m.createdAt = c.getLong(3);
                out.add(m);
            }
        } finally {
            c.close();
        }
        return out;
    }

    public long insertMemory(long characterId, String content) {
        ContentValues v = new ContentValues();
        v.put("character_id", characterId);
        v.put("content", content);
        v.put("created_at", System.currentTimeMillis());
        return getWritableDatabase().insert("memories", null, v);
    }

    public void deleteMemory(long id) {
        getWritableDatabase().delete("memories", "id=?", new String[]{String.valueOf(id)});
    }

    private static String safe(String s) {
        return s == null ? "" : s;
    }
}
