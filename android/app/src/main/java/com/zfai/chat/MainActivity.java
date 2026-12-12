package com.zfai.chat;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Bundle;
import android.speech.RecognizerIntent;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import java.util.ArrayList;

/**
 * 页面壳：底部四个标签（对话 / 角色 / 记忆 / 设置），页面常驻、切换只改可见性，
 * 这样来回切不会丢滚动位置和正在生成的内容。
 */
public class MainActivity extends Activity implements ChatView.Host {

    private static final int REQ_VOICE = 3001;
    private static final int REQ_MIC_PERM = 3002;
    private static final int REQ_IMAGE = 3003;

    public interface VoiceResult {
        void onText(String text);
    }

    private FrameLayout content;
    private ChatView chatView;
    private CharactersView charactersView;
    private MemoryView memoryView;
    private SettingsView settingsView;

    private final ArrayList<TextView> tabLabels = new ArrayList<>();
    private final ArrayList<LinearLayout> tabBoxes = new ArrayList<>();
    private final ArrayList<android.widget.ImageView> tabIcons = new ArrayList<>();
    private VoiceResult pendingVoice;
    private ChatView.ImageResult pendingImage;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().setStatusBarColor(Ui.BG);
        getWindow().setNavigationBarColor(Ui.BG);

        ensureCharacter();

        FrameLayout frame = new FrameLayout(this);
        frame.setBackgroundColor(Ui.BG);
        frame.addView(new AuroraView(this), new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        LinearLayout root = Ui.column(this);
        root.setBackgroundColor(0x00000000);
        frame.addView(root, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        setContentView(frame);

        content = new FrameLayout(this);
        content.setBackgroundColor(0x00000000);
        root.addView(content, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));

        chatView = new ChatView(this, this);
        charactersView = new CharactersView(this, this);
        memoryView = new MemoryView(this, this);
        settingsView = new SettingsView(this, this);

        content.addView(chatView, Ui.matchMatch());
        content.addView(charactersView, Ui.matchMatch());
        content.addView(memoryView, Ui.matchMatch());
        content.addView(settingsView, Ui.matchMatch());

        root.addView(buildTabs());

        select(0);
    }

    // ------------------------------------------------------------------
    private void ensureCharacter() {
        if (!ZfApp.store.characters().isEmpty()) {
            long saved = ZfApp.prefs.getLong("current_character", -1);
            long chosen = ZfApp.store.character(saved) != null
                    ? saved : ZfApp.store.characters().get(0).id;
            ZfApp.currentCharacterId = chosen;
            return;
        }
        Store.Character ch = new Store.Character();
        ch.name = "ZF";
        ch.tagline = "你的随身 AI";
        ch.persona = "你是 ZF，一个住在手机里的 AI 伙伴。说话自然、直接、有温度，"
                + "会接住对方的情绪，不端着，也不说教。回答尽量短，像真人在聊天。";
        ch.greeting = "我在。想聊点什么？";
        long id = ZfApp.store.insertCharacter(ch);
        ZfApp.currentCharacterId = id;
        ZfApp.prefs.edit().putLong("current_character", id).apply();
    }

    private View buildTabs() {
        FrameLayout dock = new FrameLayout(this);
        dock.setBackgroundColor(0x00000000);
        dock.setPadding(Ui.dp(this, 14), 0, Ui.dp(this, 14), Ui.dp(this, 10));

        LinearLayout bar = Ui.row(this);
        bar.setBackground(Ui.round(0xE60C111A, 24, Ui.BORDER, 0.8f, this));
        bar.setPadding(Ui.dp(this, 4), Ui.dp(this, 4), Ui.dp(this, 4), Ui.dp(this, 4));
        bar.setElevation(Ui.dp(this, 12));
        FrameLayout.LayoutParams barLp = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, Ui.dp(this, 64));
        barLp.gravity = Gravity.BOTTOM;
        bar.setLayoutParams(barLp);

        final int[] icons = {R.drawable.ic_chat, R.drawable.ic_users,
                R.drawable.ic_memory, R.drawable.ic_settings};
        String[] names = {"对话", "角色", "记忆", "设置"};
        for (int i = 0; i < names.length; i++) {
            final int index = i;
            LinearLayout tab = Ui.column(this);
            tab.setGravity(Gravity.CENTER);
            tab.setBackground(i == 0 ? Ui.softPill(18, this) : null);
            tab.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    select(index);
                }
            });

            android.widget.ImageView icon = Ui.icon(this, icons[i],
                    i == 0 ? Ui.TEXT : Ui.MUTED, 20);
            LinearLayout.LayoutParams iconLp = new LinearLayout.LayoutParams(
                    Ui.dp(this, 20), Ui.dp(this, 20));
            tab.addView(icon, iconLp);

            TextView label = Ui.text(this, names[i], i == 0 ? Ui.TEXT : Ui.MUTED, 10.5f, false);
            label.setGravity(Gravity.CENTER);
            label.setPadding(0, Ui.dp(this, 4), 0, 0);
            tab.addView(label);

            tabLabels.add(label);
            tabBoxes.add(tab);
            tabIcons.add(icon);
            Ui.pressable(tab, 0x1AFFFFFF);
            LinearLayout.LayoutParams tabLp = new LinearLayout.LayoutParams(0,
                    ViewGroup.LayoutParams.MATCH_PARENT, 1f);
            tabLp.setMargins(Ui.dp(this, 2), Ui.dp(this, 3),
                    Ui.dp(this, 2), Ui.dp(this, 3));
            bar.addView(tab, tabLp);
        }
        dock.addView(bar);
        return dock;
    }

    private void select(int index) {
        if (chatView == null) return;
        chatView.setVisibility(index == 0 ? View.VISIBLE : View.GONE);
        charactersView.setVisibility(index == 1 ? View.VISIBLE : View.GONE);
        memoryView.setVisibility(index == 2 ? View.VISIBLE : View.GONE);
        settingsView.setVisibility(index == 3 ? View.VISIBLE : View.GONE);
        for (int i = 0; i < tabLabels.size(); i++) {
            boolean on = i == index;
            tabLabels.get(i).setTextColor(on ? Ui.TEXT : Ui.MUTED);
            tabLabels.get(i).setTypeface(null, on
                    ? android.graphics.Typeface.BOLD : android.graphics.Typeface.NORMAL);
            if (i < tabIcons.size()) {
                tabIcons.get(i).setColorFilter(on ? Ui.TEXT : Ui.MUTED);
            }
            tabBoxes.get(i).setBackground(on ? Ui.softPill(18, this) : null);
        }
        if (index == 0) chatView.onShown();
        if (index == 1) charactersView.reload();
        if (index == 2) memoryView.reload();
        if (index == 3) settingsView.reload();
    }

    // ------------------------------------------------------------------
    // ChatView.Host
    // ------------------------------------------------------------------
    @Override
    public long currentCharacterId() {
        return ZfApp.currentCharacterId;
    }

    @Override
    public void setCurrentCharacter(long id) {
        ZfApp.currentCharacterId = id;
        ZfApp.prefs.edit().putLong("current_character", id).apply();
        chatView.reload();
        memoryView.reload();
    }

    @Override
    public void goChat() {
        select(0);
    }

    @Override
    public void goCharacters() {
        select(1);
    }

    @Override
    public void goSettings() {
        select(3);
    }

    @Override
    public void openPc() {
        startActivity(new Intent(this, WebChatActivity.class));
    }

    @Override
    public void onCharactersChanged() {
        charactersView.reload();
        chatView.reload();
        memoryView.reload();
    }

    @Override
    public void listen(final VoiceResult cb) {
        if (checkSelfPermission(android.Manifest.permission.RECORD_AUDIO)
                != PackageManager.PERMISSION_GRANTED) {
            pendingVoice = cb;
            requestPermissions(new String[]{android.Manifest.permission.RECORD_AUDIO}, REQ_MIC_PERM);
            return;
        }
        startRecognizer(cb);
    }

    private void startRecognizer(VoiceResult cb) {
        Intent intent = new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH);
        intent.putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL,
                RecognizerIntent.LANGUAGE_MODEL_FREE_FORM);
        intent.putExtra(RecognizerIntent.EXTRA_LANGUAGE, "zh-CN");
        intent.putExtra(RecognizerIntent.EXTRA_PROMPT, "说话，说完自动识别");
        intent.putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1);
        try {
            pendingVoice = cb;
            startActivityForResult(intent, REQ_VOICE);
        } catch (Exception e) {
            pendingVoice = null;
            toast("这台手机没有语音识别服务");
        }
    }

    @Override
    public void pickImage(ChatView.ImageResult cb) {
        Intent intent = new Intent(Intent.ACTION_GET_CONTENT);
        intent.setType("image/*");
        intent.addCategory(Intent.CATEGORY_OPENABLE);
        intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        try {
            pendingImage = cb;
            startActivityForResult(Intent.createChooser(intent, "选择图片"), REQ_IMAGE);
        } catch (Exception e) {
            pendingImage = null;
            toast("这台手机没有可用的图片选择器");
        }
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(requestCode, permissions, results);
        if (requestCode == REQ_MIC_PERM) {
            if (results.length > 0 && results[0] == PackageManager.PERMISSION_GRANTED) {
                if (pendingVoice != null) startRecognizer(pendingVoice);
            } else {
                pendingVoice = null;
                toast("没有麦克风权限，语音输入用不了");
            }
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        if (requestCode == REQ_VOICE) {
            VoiceResult cb = pendingVoice;
            pendingVoice = null;
            if (resultCode == RESULT_OK && data != null && cb != null) {
                ArrayList<String> texts =
                        data.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS);
                if (texts != null && !texts.isEmpty()) cb.onText(texts.get(0));
            }
            return;
        }
        if (requestCode == REQ_IMAGE) {
            ChatView.ImageResult cb = pendingImage;
            pendingImage = null;
            if (resultCode == RESULT_OK && data != null && data.getData() != null && cb != null) {
                cb.onImage(data.getData());
            }
            return;
        }
        super.onActivityResult(requestCode, resultCode, data);
    }

    @Override
    public void toast(String text) {
        Toast.makeText(this, text, Toast.LENGTH_SHORT).show();
    }

    @Override
    public void confirm(String title, String message, final Runnable onYes) {
        Ui.dialog(this)
                .setTitle(title)
                .setMessage(message)
                .setNegativeButton("取消", null)
                .setPositiveButton("确定", new android.content.DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(android.content.DialogInterface d, int w) {
                        onYes.run();
                    }
                })
                .show();
    }

    @Override
    public void onBackPressed() {
        if (chatView == null) {
            super.onBackPressed();
            return;
        }
        if (!chatView.isShown()) {
            select(0);
            return;
        }
        if (chatView.handleBack()) {
            return;
        }
        super.onBackPressed();
    }
}
