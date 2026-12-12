package com.zfai.chat;

import android.content.Context;
import android.media.MediaPlayer;
import android.speech.tts.TextToSpeech;
import android.text.TextUtils;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.Locale;

/**
 * 朗读：默认走系统 TTS；设置里切到 M5-TTS 后，
 * 调 OpenAI 兼容的 /audio/speech 拿 WAV，拿不到就回退系统朗读。
 */
public final class Speaker {

    public interface Listener {
        void onError(String message);
    }

    private static Speaker instance;

    private final Context context;
    private final TextToSpeech tts;
    private volatile boolean ready;
    private MediaPlayer player;
    private HttpURLConnection conn;
    private int seq;

    public static synchronized Speaker get(Context context) {
        if (instance == null) {
            instance = new Speaker(context.getApplicationContext());
        }
        return instance;
    }

    private Speaker(Context context) {
        this.context = context;
        cleanupCache();
        tts = new TextToSpeech(context, new TextToSpeech.OnInitListener() {
            @Override
            public void onInit(int status) {
                if (status != TextToSpeech.SUCCESS) {
                    ready = false;
                    return;
                }
                try {
                    int r = tts.setLanguage(Locale.CHINA);
                    ready = r != TextToSpeech.LANG_MISSING_DATA
                            && r != TextToSpeech.LANG_NOT_SUPPORTED;
                } catch (Exception e) {
                    ready = false;
                }
            }
        });
    }

    public boolean ready() {
        return ready;
    }

    public void speak(String text) {
        speak(text, null, null);
    }

    /**
     * @param voice 角色音色；为空时用设置里的默认音色，系统 TTS 模式下忽略。
     * @param listener 失败提示；自动朗读可以传 null，失败会静默回退。
     */
    public void speak(final String text, String voice, final Listener listener) {
        final int my = ++seq;
        stopPlayback();
        if (text == null) return;
        final String t = text.trim();
        if (t.isEmpty()) return;
        final String capped = t.length() > 4000 ? t.substring(0, 4000) : t;

        if (!"m5".equals(ZfApp.ttsEngine())) {
            speakSystem(capped, listener);
            return;
        }

        final String v = !TextUtils.isEmpty(voice) ? voice.trim() : ZfApp.ttsVoice().trim();
        new Thread(new Runnable() {
            @Override
            public void run() {
                File file = null;
                try {
                    file = fetch(capped, v, my);
                    if (file == null || my != seq) {
                        if (file != null) file.delete();
                        return;
                    }
                    final File ready = file;
                    new android.os.Handler(context.getMainLooper()).post(new Runnable() {
                        @Override
                        public void run() {
                            if (my != seq) {
                                ready.delete();
                                return;
                            }
                            play(ready, capped, listener, my);
                        }
                    });
                } catch (final Exception e) {
                    if (file != null) file.delete();
                    if (my != seq) return;
                    final String why = friendly(e);
                    new android.os.Handler(context.getMainLooper()).post(new Runnable() {
                        @Override
                        public void run() {
                            if (my != seq) return;
                            if (listener != null) {
                                listener.onError("M5-TTS 不可用：" + why + "，已改用系统朗读");
                            }
                            speakSystem(capped, null);
                        }
                    });
                }
            }
        }, "zfai-m5-tts").start();
    }

    private void speakSystem(String text, Listener listener) {
        if (!ready) {
            if (listener != null) listener.onError("系统 TTS 还没准备好");
            return;
        }
        try {
            tts.speak(text, TextToSpeech.QUEUE_FLUSH, null, "zfai");
        } catch (Exception e) {
            if (listener != null) listener.onError("系统朗读失败：" + friendly(e));
        }
    }

    private File fetch(String text, String voice, int my) throws Exception {
        String base = ZfApp.ttsUrl();
        if (TextUtils.isEmpty(base)) throw new IllegalArgumentException("没有填写 M5-TTS 地址");
        String endpoint = endpoint(base);
        HttpURLConnection c = (HttpURLConnection) new URL(endpoint).openConnection();
        conn = c;
        try {
            c.setRequestMethod("POST");
            c.setConnectTimeout(8000);
            c.setReadTimeout(120000);
            c.setDoOutput(true);
            c.setRequestProperty("Content-Type", "application/json; charset=utf-8");
            c.setRequestProperty("Accept", "audio/wav");

            JSONObject body = new JSONObject();
            body.put("model", ZfApp.ttsModel());
            body.put("input", text);
            body.put("response_format", "wav");
            if (!TextUtils.isEmpty(voice)) body.put("voice", voice);

            byte[] payload = body.toString().getBytes("UTF-8");
            c.setFixedLengthStreamingMode(payload.length);
            try (java.io.OutputStream os = c.getOutputStream()) {
                os.write(payload);
            }

            int code = c.getResponseCode();
            if (code >= 400) {
                String detail = new String(readAll(c.getErrorStream()), "UTF-8");
                throw new IllegalStateException("HTTP " + code + (detail.isEmpty() ? "" : "：" + brief(detail)));
            }
            byte[] audio = readAll(c.getInputStream());
            if (audio.length < 64) throw new IllegalStateException("服务返回了空音频");
            if (my != seq) return null;

            File out = new File(context.getCacheDir(), "tts_" + my + ".wav");
            try (FileOutputStream fos = new FileOutputStream(out)) {
                fos.write(audio);
            }
            return out;
        } finally {
            c.disconnect();
            if (conn == c) conn = null;
        }
    }

    private void play(final File file, final String text, final Listener listener, final int my) {
        try {
            MediaPlayer mp = new MediaPlayer();
            player = mp;
            mp.setDataSource(file.getAbsolutePath());
            mp.setOnPreparedListener(new MediaPlayer.OnPreparedListener() {
                @Override
                public void onPrepared(MediaPlayer p) {
                    if (my == seq && player == p) {
                        try {
                            p.start();
                        } catch (Exception ignored) {
                        }
                    }
                }
            });
            mp.setOnCompletionListener(new MediaPlayer.OnCompletionListener() {
                @Override
                public void onCompletion(MediaPlayer p) {
                    p.release();
                    if (player == p) player = null;
                    file.delete();
                }
            });
            mp.setOnErrorListener(new MediaPlayer.OnErrorListener() {
                @Override
                public boolean onError(MediaPlayer p, int what, int extra) {
                    p.release();
                    if (player == p) player = null;
                    file.delete();
                    if (my == seq) {
                        if (listener != null) {
                            listener.onError("M5-TTS 音频播放失败，已改用系统朗读");
                        }
                        speakSystem(text, null);
                    }
                    return true;
                }
            });
            mp.prepareAsync();
        } catch (Exception e) {
            if (player != null) {
                try {
                    player.release();
                } catch (Exception ignored) {
                }
                player = null;
            }
            file.delete();
            if (listener != null) listener.onError("M5-TTS 播放失败：" + friendly(e));
            speakSystem(text, null);
        }
    }

    public void stop() {
        seq++;
        stopPlayback();
    }

    private void stopPlayback() {
        try {
            tts.stop();
        } catch (Exception ignored) {
        }
        if (player != null) {
            try {
                player.stop();
            } catch (Exception ignored) {
            }
            try {
                player.release();
            } catch (Exception ignored) {
            }
            player = null;
        }
        HttpURLConnection c = conn;
        conn = null;
        if (c != null) {
            try {
                c.disconnect();
            } catch (Exception ignored) {
            }
        }
    }

    static String endpoint(String base) {
        String b = base == null ? "" : base.trim();
        if (b.isEmpty()) b = "http://192.168.0.100:8891/v1";
        if (!b.contains("://")) b = "http://" + b;
        while (b.endsWith("/")) b = b.substring(0, b.length() - 1);
        if (b.endsWith("/audio/speech")) return b;
        if (b.endsWith("/v1")) return b + "/audio/speech";
        return b + "/v1/audio/speech";
    }

    private static byte[] readAll(InputStream is) throws Exception {
        if (is == null) return new byte[0];
        try (InputStream in = is; ByteArrayOutputStream bos = new ByteArrayOutputStream()) {
            byte[] buf = new byte[8192];
            int n;
            while ((n = in.read(buf)) > 0) bos.write(buf, 0, n);
            return bos.toByteArray();
        }
    }

    private static String brief(String s) {
        String t = s == null ? "" : s.replaceAll("\\s+", " ").trim();
        try {
            JSONObject o = new JSONObject(t);
            JSONObject err = o.optJSONObject("error");
            if (err != null) t = err.optString("message", t);
            else t = o.optString("message", t);
        } catch (Exception ignored) {
        }
        return t.length() > 180 ? t.substring(0, 180) + "…" : t;
    }

    private static String friendly(Exception e) {
        String m = e.getMessage();
        if (m == null) m = e.getClass().getSimpleName();
        if (m.contains("Unable to resolve host")) return "地址解析不了";
        if (m.contains("Connection refused")) return "服务没启动或端口不对";
        if (m.contains("timed out") || m.contains("timeout")) return "连接超时";
        if (m.contains("CLEARTEXT")) return "系统禁止明文 HTTP";
        return m;
    }

    private void cleanupCache() {
        File[] files = context.getCacheDir().listFiles();
        if (files == null) return;
        long cutoff = System.currentTimeMillis() - 6 * 3600_000L;
        for (File f : files) {
            if (f.getName().startsWith("tts_") && f.getName().endsWith(".wav")
                    && f.lastModified() < cutoff) {
                //noinspection ResultOfMethodCallIgnored
                f.delete();
            }
        }
    }
}
