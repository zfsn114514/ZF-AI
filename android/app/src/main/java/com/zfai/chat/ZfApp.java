package com.zfai.chat;

import android.app.Application;
import android.content.SharedPreferences;

/** 全局持有数据库与偏好；页面之间只通过它和 MainActivity 说话。 */
public class ZfApp extends Application {

    public static final String P_BASE_URL = "base_url";
    public static final String P_API_KEY = "api_key";
    public static final String P_MODEL = "model";
    public static final String P_TEMP = "temperature";
    public static final String P_MAX_TOKENS = "max_tokens";
    public static final String P_HISTORY = "history_limit";
    public static final String P_AUTO_READ = "auto_read";
    public static final String P_EXTRA_PROMPT = "extra_prompt";

    public static Store store;
    public static SharedPreferences prefs;

    public static long currentCharacterId = -1;

    @Override
    public void onCreate() {
        super.onCreate();
        store = new Store(this);
        prefs = getSharedPreferences("zfai", MODE_PRIVATE);
    }

    public static ChatClient.Config config() {
        ChatClient.Config c = new ChatClient.Config();
        c.baseUrl = prefs.getString(P_BASE_URL, "https://api.deepseek.com/v1");
        c.apiKey = prefs.getString(P_API_KEY, "");
        c.model = prefs.getString(P_MODEL, "deepseek-chat");
        c.temperature = prefs.getFloat(P_TEMP, 0.8f);
        c.maxTokens = prefs.getInt(P_MAX_TOKENS, 0);
        return c;
    }

    public static int historyLimit() {
        return Math.max(4, prefs.getInt(P_HISTORY, 24));
    }

    public static boolean autoRead() {
        return prefs.getBoolean(P_AUTO_READ, false);
    }

    public static String extraPrompt() {
        return prefs.getString(P_EXTRA_PROMPT, "");
    }

    /** 有地址即可用；Key 只在非局域网服务上必填（本地 Ollama 不校验 Key）。 */
    public static boolean configured() {
        String url = prefs.getString(P_BASE_URL, "");
        String key = prefs.getString(P_API_KEY, "");
        if (url == null || url.trim().isEmpty()) return false;
        if (key != null && !key.trim().isEmpty()) return true;
        String u = url.trim().toLowerCase();
        return u.contains("localhost") || u.contains("127.0.0.1")
                || u.contains("192.168.") || u.contains("10.") || u.startsWith("http://[");
    }
}
