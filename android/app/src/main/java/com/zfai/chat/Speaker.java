package com.zfai.chat;

import android.content.Context;
import android.speech.tts.TextToSpeech;

import java.util.Locale;

/** 系统 TTS 朗读。初始化是异步的，没就绪时静默跳过，不阻塞界面。 */
public final class Speaker {

    private static Speaker instance;

    private final TextToSpeech tts;
    private volatile boolean ready;

    public static synchronized Speaker get(Context context) {
        if (instance == null) {
            instance = new Speaker(context.getApplicationContext());
        }
        return instance;
    }

    private Speaker(Context context) {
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
        if (!ready || text == null) return;
        String t = text.trim();
        if (t.isEmpty()) return;
        if (t.length() > 4000) t = t.substring(0, 4000);
        tts.speak(t, TextToSpeech.QUEUE_FLUSH, null, "zfai");
    }

    public void stop() {
        if (tts != null) {
            try {
                tts.stop();
            } catch (Exception ignored) {
            }
        }
    }
}
