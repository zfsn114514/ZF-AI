package com.zfai.chat;

import android.os.Handler;
import android.os.Looper;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;

/**
 * OpenAI 兼容的流式对话客户端。
 *
 * 只依赖 {@code /chat/completions}，所以 OpenAI、DeepSeek、Moonshot、通义、
 * 本地 one-api 之类的服务都能直接接。回调统一切回主线程，页面里不用再 post。
 */
public class ChatClient {

    public static class Config {
        public String baseUrl = "https://api.deepseek.com/v1";
        public String apiKey = "";
        public String model = "deepseek-chat";
        public double temperature = 0.8;
        public int maxTokens = 0;
    }

    public interface Callback {
        void onDelta(String text);

        void onDone();

        void onError(String message);
    }

    /** 设置页「测试连接」的回调。 */
    public interface Probe {
        void onResult(boolean ok, String message);
    }

    /**
     * 请求 {@code /models} 判断地址和 Key 是否可用，比发一条真消息便宜得多。
     * 有些兼容服务没实现 /models，会退化成只判断能否建立连接。
     */
    public void probe(final Config cfg, final Probe cb) {
        new Thread(new Runnable() {
            @Override
            public void run() {
                final String[] out = new String[2];
                try {
                    String root = root(cfg.baseUrl);
                    HttpURLConnection c = (HttpURLConnection) new URL(root + "/models").openConnection();
                    c.setConnectTimeout(8000);
                    c.setReadTimeout(8000);
                    if (cfg.apiKey != null && !cfg.apiKey.trim().isEmpty()) {
                        c.setRequestProperty("Authorization", "Bearer " + cfg.apiKey.trim());
                    }
                    int code = c.getResponseCode();
                    if (code >= 200 && code < 300) {
                        out[0] = "1";
                        out[1] = "连接正常：" + root;
                    } else if (code == 404) {
                        out[0] = "1";
                        out[1] = "地址能连通，但该服务没有 /models 接口，直接发消息试试";
                    } else {
                        out[0] = "0";
                        out[1] = friendlyHttp(code, readAll(c.getErrorStream()));
                    }
                    c.disconnect();
                } catch (Exception e) {
                    out[0] = "0";
                    out[1] = describe(e);
                }
                main.post(new Runnable() {
                    @Override
                    public void run() {
                        cb.onResult("1".equals(out[0]), out[1]);
                    }
                });
            }
        }, "zfai-probe").start();
    }

    /** 把 base 归一化成根地址（去掉 /chat/completions 与尾斜杠）。 */
    static String root(String base) {
        String b = base == null ? "" : base.trim();
        if (b.isEmpty()) b = "https://api.deepseek.com/v1";
        if (!b.contains("://")) {
            boolean local = b.startsWith("localhost") || b.startsWith("127.")
                    || b.startsWith("10.") || b.startsWith("192.168.") || b.startsWith("[");
            b = (local ? "http://" : "https://") + b;
        }
        while (b.endsWith("/")) b = b.substring(0, b.length() - 1);
        if (b.endsWith("/chat/completions")) {
            b = b.substring(0, b.length() - "/chat/completions".length());
        }
        return b;
    }

    private final Handler main = new Handler(Looper.getMainLooper());
    private volatile HttpURLConnection conn;
    private volatile boolean cancelled;

    public void cancel() {
        cancelled = true;
        HttpURLConnection c = conn;
        if (c != null) {
            try {
                c.disconnect();
            } catch (Exception ignored) {
            }
        }
    }

    public boolean cancelled() {
        return cancelled;
    }

    public void stream(final Config cfg, final JSONArray messages, final Callback cb) {
        cancelled = false;
        new Thread(new Runnable() {
            @Override
            public void run() {
                doStream(cfg, messages, cb);
            }
        }, "zfai-chat").start();
    }

    private void doStream(Config cfg, JSONArray messages, Callback cb) {
        lastFullText = null;
        HttpURLConnection c = null;
        try {
            String url = endpoint(cfg.baseUrl);
            c = (HttpURLConnection) new URL(url).openConnection();
            conn = c;
            c.setRequestMethod("POST");
            c.setConnectTimeout(15000);
            c.setReadTimeout(180000);
            c.setDoOutput(true);
            c.setRequestProperty("Content-Type", "application/json; charset=utf-8");
            c.setRequestProperty("Accept", "text/event-stream");
            if (cfg.apiKey != null && !cfg.apiKey.trim().isEmpty()) {
                c.setRequestProperty("Authorization", "Bearer " + cfg.apiKey.trim());
            }

            JSONObject body = new JSONObject();
            body.put("model", cfg.model);
            body.put("messages", messages);
            body.put("stream", true);
            body.put("temperature", cfg.temperature);
            if (cfg.maxTokens > 0) {
                body.put("max_tokens", cfg.maxTokens);
            }

            byte[] payload = body.toString().getBytes("UTF-8");
            c.setFixedLengthStreamingMode(payload.length);
            OutputStream os = c.getOutputStream();
            os.write(payload);
            os.flush();
            os.close();

            int code = c.getResponseCode();
            if (code >= 400) {
                String detail = readAll(code >= 400 ? c.getErrorStream() : c.getInputStream());
                emitError(cb, friendlyHttp(code, detail));
                return;
            }

            BufferedReader br = new BufferedReader(
                    new InputStreamReader(c.getInputStream(), "UTF-8"));
            String line;
            boolean gotAny = false;
            while (!cancelled && (line = br.readLine()) != null) {
                if (line.isEmpty() || line.startsWith(":")) continue;
                if (!line.startsWith("data:")) continue;
                String data = line.substring(5).trim();
                if ("[DONE]".equals(data)) break;
                String delta = parseDelta(data);
                if (delta != null && !delta.isEmpty()) {
                    gotAny = true;
                    emitDelta(cb, delta);
                }
            }
            try {
                br.close();
            } catch (Exception ignored) {
            }
            if (cancelled) {
                emitDone(cb);
                return;
            }
            if (!gotAny) {
                // 有的服务在最后一帧才给出整段文本，或者直接返回非流式结构
                String whole = lastFullText;
                if (whole != null && !whole.isEmpty()) {
                    emitDelta(cb, whole);
                    gotAny = true;
                }
            }
            emitDone(cb);
        } catch (Exception exc) {
            if (!cancelled) {
                emitError(cb, "请求失败：" + describe(exc));
            } else {
                emitDone(cb);
            }
        } finally {
            if (c != null) {
                try {
                    c.disconnect();
                } catch (Exception ignored) {
                }
            }
            conn = null;
        }
    }

    private volatile String lastFullText = null;

    private String parseDelta(String data) {
        try {
            JSONObject o = new JSONObject(data);
            JSONArray choices = o.optJSONArray("choices");
            if (choices == null || choices.length() == 0) {
                JSONObject err = o.optJSONObject("error");
                if (err != null) {
                    return null;
                }
                return null;
            }
            JSONObject choice = choices.optJSONObject(0);
            if (choice == null) return null;
            JSONObject delta = choice.optJSONObject("delta");
            if (delta != null) {
                String content = delta.optString("content", "");
                if (!content.isEmpty()) return content;
                return null;
            }
            JSONObject message = choice.optJSONObject("message");
            if (message != null) {
                String content = message.optString("content", "");
                if (!content.isEmpty()) {
                    lastFullText = content;
                }
            }
            return null;
        } catch (Exception e) {
            return null;
        }
    }

    private void emitDelta(final Callback cb, final String text) {
        main.post(new Runnable() {
            @Override
            public void run() {
                cb.onDelta(text);
            }
        });
    }

    private void emitDone(final Callback cb) {
        main.post(new Runnable() {
            @Override
            public void run() {
                cb.onDone();
            }
        });
    }

    private void emitError(final Callback cb, final String message) {
        main.post(new Runnable() {
            @Override
            public void run() {
                cb.onError(message);
            }
        });
    }

    // ------------------------------------------------------------------
    static String endpoint(String base) {
        return root(base) + "/chat/completions";
    }

    private static String readAll(InputStream is) {
        if (is == null) return "";
        try {
            ByteArrayOutputStream bos = new ByteArrayOutputStream();
            byte[] buf = new byte[4096];
            int n;
            while ((n = is.read(buf)) > 0) bos.write(buf, 0, n);
            return new String(bos.toByteArray(), "UTF-8");
        } catch (Exception e) {
            return "";
        }
    }

    private static String friendlyHttp(int code, String body) {
        String detail = "";
        try {
            JSONObject o = new JSONObject(body);
            JSONObject err = o.optJSONObject("error");
            if (err != null) detail = err.optString("message", "");
            if (detail.isEmpty()) detail = o.optString("message", "");
        } catch (Exception ignored) {
            if (body != null && body.length() > 0 && body.length() < 300) detail = body;
        }
        if (detail.length() > 240) detail = detail.substring(0, 240) + "…";
        if (code == 401) return "API Key 不对或没填（401）" + suffix(detail);
        if (code == 403) return "这个 Key 没有访问该模型的权限（403）" + suffix(detail);
        if (code == 404) return "地址或模型名不对（404）" + suffix(detail);
        if (code == 429) return "请求太频繁或额度用完了（429）" + suffix(detail);
        if (code >= 500) return "模型服务出错了（" + code + "）" + suffix(detail);
        return "模型服务返回 " + code + suffix(detail);
    }

    private static String suffix(String detail) {
        return detail == null || detail.isEmpty() ? "" : "：" + detail;
    }

    private static String describe(Exception e) {
        String msg = e.getMessage();
        if (msg == null) msg = e.getClass().getSimpleName();
        if (msg.contains("Unable to resolve host")) return "域名解析不了，检查网络或地址写错";
        if (msg.contains("timed out") || msg.contains("timeout")) return "连接超时，网络太慢或地址不通";
        if (msg.contains("Connection refused")) return "对方拒绝连接，地址或端口不对";
        if (msg.contains("SSL") || msg.contains("Certificate")) return "HTTPS 证书校验失败";
        return msg;
    }
}
