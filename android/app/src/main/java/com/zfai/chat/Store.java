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
    private static final int VERSION = 1;

    public static class Character {
        public long id;
        public String name = "";
        public String tagline = "";
        public String persona = "";
        public String greeting = "";
        public long createdAt;
    }

    public static class Message {
        public long id;
        public long characterId;
        public String role = "assistant"; // user / assistant
        public String content = "";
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
    }

    @Override
    public void onCreate(SQLiteDatabase db) {
        db.execSQL("CREATE TABLE characters(" +
                "id INTEGER PRIMARY KEY AUTOINCREMENT," +
                "name TEXT NOT NULL," +
                "tagline TEXT," +
                "persona TEXT," +
                "greeting TEXT," +
                "created_at INTEGER)");
        db.execSQL("CREATE TABLE messages(" +
                "id INTEGER PRIMARY KEY AUTOINCREMENT," +
                "character_id INTEGER NOT NULL," +
                "role TEXT NOT NULL," +
                "content TEXT," +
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
        // 结构还没变过；将来升级在这里按版本号补列
    }

    // ------------------------------------------------------------------
    // 角色
    // ------------------------------------------------------------------
    public List<Character> characters() {
        List<Character> out = new ArrayList<>();
        Cursor c = getReadableDatabase().rawQuery(
                "SELECT id, name, tagline, persona, greeting, created_at FROM characters ORDER BY id", null);
        try {
            while (c.moveToNext()) {
                Character ch = new Character();
                ch.id = c.getLong(0);
                ch.name = safe(c.getString(1));
                ch.tagline = safe(c.getString(2));
                ch.persona = safe(c.getString(3));
                ch.greeting = safe(c.getString(4));
                ch.createdAt = c.getLong(5);
                out.add(ch);
            }
        } finally {
            c.close();
        }
        return out;
    }

    public Character character(long id) {
        Cursor c = getReadableDatabase().rawQuery(
                "SELECT id, name, tagline, persona, greeting, created_at FROM characters WHERE id=?",
                new String[]{String.valueOf(id)});
        try {
            if (c.moveToNext()) {
                Character ch = new Character();
                ch.id = c.getLong(0);
                ch.name = safe(c.getString(1));
                ch.tagline = safe(c.getString(2));
                ch.persona = safe(c.getString(3));
                ch.greeting = safe(c.getString(4));
                ch.createdAt = c.getLong(5);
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
        v.put("created_at", System.currentTimeMillis());
        return getWritableDatabase().insert("characters", null, v);
    }

    public void updateCharacter(Character ch) {
        ContentValues v = new ContentValues();
        v.put("name", ch.name);
        v.put("tagline", ch.tagline);
        v.put("persona", ch.persona);
        v.put("greeting", ch.greeting);
        getWritableDatabase().update("characters", v, "id=?",
                new String[]{String.valueOf(ch.id)});
    }

    public void deleteCharacter(long id) {
        SQLiteDatabase db = getWritableDatabase();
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
                ? "SELECT id, character_id, role, content, created_at, error FROM messages " +
                  "WHERE character_id=? ORDER BY id DESC LIMIT " + limit
                : "SELECT id, character_id, role, content, created_at, error FROM messages " +
                  "WHERE character_id=? ORDER BY id";
        Cursor c = getReadableDatabase().rawQuery(sql, new String[]{String.valueOf(characterId)});
        try {
            while (c.moveToNext()) {
                Message m = new Message();
                m.id = c.getLong(0);
                m.characterId = c.getLong(1);
                m.role = safe(c.getString(2));
                m.content = safe(c.getString(3));
                m.createdAt = c.getLong(4);
                m.error = c.getInt(5) != 0;
                out.add(m);
            }
        } finally {
            c.close();
        }
        if (limit > 0) java.util.Collections.reverse(out);
        return out;
    }

    public long insertMessage(Message m) {
        ContentValues v = new ContentValues();
        long now = System.currentTimeMillis();
        v.put("character_id", m.characterId);
        v.put("role", m.role);
        v.put("content", m.content);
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
        getWritableDatabase().delete("messages", "id=?", new String[]{String.valueOf(id)});
    }

    public void clearMessages(long characterId) {
        getWritableDatabase().delete("messages", "character_id=?",
                new String[]{String.valueOf(characterId)});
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
