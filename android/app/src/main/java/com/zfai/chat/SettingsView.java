package com.zfai.chat;

import android.app.AlertDialog;
import android.content.Context;
import android.content.DialogInterface;
import android.content.Intent;
import android.text.InputType;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Switch;
import android.widget.TextView;

import java.util.List;

/** 设置页：模型接入、聊天行为、数据清理。改完点底部保存才落盘。 */
public class SettingsView extends LinearLayout {

    private final ChatView.Host host;
    private final EditText baseUrl;
    private final EditText apiKey;
    private final EditText model;
    private final EditText temperature;
    private final EditText history;
    private final EditText maxTokens;
    private final EditText extra;
    private final Switch autoRead;
    private final TextView status;
    private EditText pcUrl;
    private EditText pcToken;

    public SettingsView(Context context, ChatView.Host host) {
        super(context);
        this.host = host;
        setOrientation(VERTICAL);
        setBackgroundColor(0x00000000);

        LinearLayout header = Ui.row(context);
        header.setPadding(Ui.dp(context, 18), Ui.dp(context, 14),
                Ui.dp(context, 18), Ui.dp(context, 4));
        TextView title = Ui.text(context, "设置", Ui.TEXT, 22, true);
        header.addView(title, new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        header.addView(Ui.pill(context, "v" + UpdateChecker.currentVersion(context), Ui.FAINT));
        addView(header, Ui.matchWrap());

        status = Ui.text(context, "", Ui.MUTED, 11.5f, false);
        status.setPadding(Ui.dp(context, 19), 0, Ui.dp(context, 19), Ui.dp(context, 10));
        addView(status);

        ScrollView scroll = new ScrollView(context);
        scroll.setFillViewport(true);
        LinearLayout box = Ui.column(context);
        box.setPadding(Ui.dp(context, 14), 0, Ui.dp(context, 14), Ui.dp(context, 12));
        scroll.addView(box, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        addView(scroll, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));

        // ---- 模型 ----
        LinearLayout api = card(context, "模型接入");
        baseUrl = field(context, "https://api.deepseek.com/v1", false);
        apiKey = field(context, "sk-…", true);
        model = field(context, "deepseek-chat", false);
        temperature = field(context, "0.8", false);
        history = field(context, "24", false);
        maxTokens = field(context, "0 表示交给服务端", false);

        api.addView(label(context, "服务地址（OpenAI 兼容）"));
        api.addView(baseUrl);
        api.addView(label(context, "API Key"));
        api.addView(apiKey);
        api.addView(label(context, "模型名"));
        api.addView(model);
        LinearLayout nums = Ui.row(context);
        nums.addView(numberBox(context, "温度 0~2", temperature),
                new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        LinearLayout.LayoutParams mid = new LinearLayout.LayoutParams(
                0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        mid.leftMargin = Ui.dp(context, 10);
        nums.addView(numberBox(context, "上下文条数", history), mid);
        api.addView(nums);
        api.addView(label(context, "单次最大 tokens"));
        api.addView(maxTokens);

        TextView preset = Ui.text(context,
                "快速填入：DeepSeek  ·  OpenAI  ·  Kimi  ·  本地 Ollama",
                Ui.ACCENT, 12, false);
        preset.setPadding(0, Ui.dp(context, 12), 0, 0);
        preset.setClickable(true);
        preset.setOnClickListener(new OnClickListener() {
            @Override
            public void onClick(View v) {
                presets();
            }
        });
        api.addView(preset);
        box.addView(api);

        // ---- 聊天 ----
        LinearLayout chat = card(context, "聊天");
        autoRead = new Switch(context);
        autoRead.setText("自动朗读回复");
        autoRead.setTextColor(Ui.TEXT);
        autoRead.setTextSize(13.5f);
        autoRead.setPadding(0, Ui.dp(context, 2), 0, Ui.dp(context, 2));
        autoRead.setTrackTintList(android.content.res.ColorStateList.valueOf(0x33FFFFFF));
        autoRead.setThumbTintList(android.content.res.ColorStateList.valueOf(Ui.ACCENT));
        chat.addView(autoRead);

        extra = field(context, "附加提示词，比如「回答控制在三句以内」", false);
        extra.setMinLines(3);
        extra.setGravity(Gravity.TOP | Gravity.START);
        extra.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE);
        chat.addView(label(context, "附加提示词（拼在 system 后面）"));
        chat.addView(extra);
        box.addView(chat);

        // ---- 连接电脑 ----
        LinearLayout pc = card(context, "连接电脑（电脑版）");
        LinearLayout pcHead = Ui.row(context);
        pcHead.addView(Ui.icon(context, R.drawable.ic_pc, Ui.ACCENT, 16));
        TextView pcTitle = Ui.text(context, "  打开电脑上的网页聊天", Ui.TEXT, 13, true);
        pcHead.addView(pcTitle);
        LinearLayout.LayoutParams headLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        headLp.bottomMargin = Ui.dp(context, 6);
        pc.addView(pcHead, headLp);
        TextView pcDesc = Ui.text(context,
                "打开电脑上 ZF AI 的网页聊天：角色、历史、记忆、模型都在电脑上，手机只是屏幕。"
                        + "需要手机和电脑连同一个 Wi-Fi，且桌面端已打开。",
                Ui.MUTED, 12, false);
        pcDesc.setLineSpacing(Ui.dp(context, 2), 1f);
        pcDesc.setPadding(0, 0, 0, Ui.dp(context, 8));
        pc.addView(pcDesc);

        pcUrl = field(context, "电脑地址，如 192.168.0.100:8777", false);
        pcUrl.setText(ZfApp.prefs.getString(WebChatActivity.P_PC_URL, WebChatActivity.DEFAULT_PC_URL));
        pc.addView(label(context, "电脑地址"));
        pc.addView(pcUrl);

        pcToken = field(context, "没设口令就留空", true);
        pcToken.setText(ZfApp.prefs.getString(WebChatActivity.P_PC_TOKEN, ""));
        pc.addView(label(context, "访问口令（可选）"));
        pc.addView(pcToken);

        TextView openPc = Ui.button(context, "打开电脑版", 0x14FFFFFF, Ui.TEXT, 13);
        openPc.setBackground(Ui.round(0x14FFFFFF, 13, Ui.BORDER_SOFT, 0.8f, context));
        LinearLayout.LayoutParams openLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        openLp.topMargin = Ui.dp(context, 12);
        openPc.setLayoutParams(openLp);
        openPc.setOnClickListener(new OnClickListener() {
            @Override
            public void onClick(View v) {
                String url = pcUrl.getText().toString().trim();
                if (url.isEmpty()) {
                    host.toast("先填电脑地址");
                    return;
                }
                ZfApp.prefs.edit()
                        .putString(WebChatActivity.P_PC_URL, url)
                        .putString(WebChatActivity.P_PC_TOKEN, pcToken.getText().toString().trim())
                        .apply();
                host.openPc();
            }
        });
        pc.addView(openPc);
        box.addView(pc);

        // ---- 数据 ----
        LinearLayout dataBox = card(context, "数据与关于");
        TextView export = Ui.text(context, "导出当前角色的聊天记录", Ui.ACCENT, 13, false);
        export.setPadding(0, Ui.dp(context, 4), 0, Ui.dp(context, 8));
        export.setClickable(true);
        export.setOnClickListener(new OnClickListener() {
            @Override
            public void onClick(View v) {
                exportChat();
            }
        });
        dataBox.addView(export);

        TextView clearAll = Ui.text(context, "清空全部本地聊天记录", Ui.DANGER, 13, false);
        clearAll.setPadding(0, Ui.dp(context, 4), 0, Ui.dp(context, 8));
        clearAll.setClickable(true);
        clearAll.setOnClickListener(new OnClickListener() {
            @Override
            public void onClick(View v) {
                host.confirm("清空全部对话", "所有角色的聊天记录都会删掉，角色和记忆保留。",
                        new Runnable() {
                            @Override
                            public void run() {
                                for (Store.Character ch : ZfApp.store.characters()) {
                                    ZfApp.store.clearMessages(ch.id);
                                }
                                host.toast("已清空");
                                host.onCharactersChanged();
                            }
                        });
            }
        });
        dataBox.addView(clearAll);

        TextView about = Ui.text(context,
                "ZF AI  安卓版 " + UpdateChecker.currentVersion(context), Ui.MUTED, 12, false);
        dataBox.addView(about);

        final TextView checkUpdate = Ui.text(context, "检查更新（GitHub）", Ui.ACCENT, 13, false);
        checkUpdate.setPadding(0, Ui.dp(context, 7), 0, Ui.dp(context, 8));
        checkUpdate.setClickable(true);
        checkUpdate.setOnClickListener(new OnClickListener() {
            @Override
            public void onClick(View v) {
                checkUpdate.setText("正在检查 GitHub…");
                checkUpdate.setTextColor(Ui.MUTED);
                checkUpdate.setClickable(false);
                new UpdateChecker().check(getContext(), new UpdateChecker.Callback() {
                    @Override
                    public void onResult(final UpdateChecker.Info info) {
                        checkUpdate.setText("检查更新（GitHub）");
                        checkUpdate.setTextColor(Ui.ACCENT);
                        checkUpdate.setClickable(true);
                        showUpdateResult(info);
                    }
                });
            }
        });
        dataBox.addView(checkUpdate);
        TextView feed = Ui.text(context, "更新来自 github.com/" + UpdateChecker.REPO,
                Ui.MUTED, 11, false);
        feed.setPadding(0, 0, 0, Ui.dp(context, 10));
        dataBox.addView(feed);

        TextView note = Ui.text(context,
                "数据只存在这台手机上；模型请求直接发往你填的服务地址，不经过第三方。",
                Ui.MUTED, 11, false);
        note.setLineSpacing(Ui.dp(context, 3), 1f);
        note.setPadding(0, Ui.dp(context, 6), 0, 0);
        dataBox.addView(note);
        box.addView(dataBox);

        // ---- 保存 / 测试 ----
        LinearLayout bottom = Ui.row(context);
        bottom.setBackground(Ui.round(0xE60C111A, 20, Ui.BORDER, 0.8f, context));
        bottom.setPadding(Ui.dp(context, 6), Ui.dp(context, 6),
                Ui.dp(context, 6), Ui.dp(context, 6));
        bottom.setElevation(Ui.dp(context, 8));
        LinearLayout.LayoutParams bottomLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        bottomLp.setMargins(Ui.dp(context, 14), Ui.dp(context, 4),
                Ui.dp(context, 14), Ui.dp(context, 10));
        bottom.setLayoutParams(bottomLp);

        TextView test = Ui.ghostButton(context, "测试连接");
        test.setTextColor(Ui.ACCENT);
        test.setBackground(Ui.round(0x14FFFFFF, 13, Ui.BORDER_SOFT, 0.8f, context));
        test.setPadding(0, Ui.dp(context, 12), 0, Ui.dp(context, 12));
        LinearLayout.LayoutParams testLp = new LinearLayout.LayoutParams(
                0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        testLp.rightMargin = Ui.dp(context, 8);
        test.setLayoutParams(testLp);
        test.setOnClickListener(new OnClickListener() {
            @Override
            public void onClick(View v) {
                probe();
            }
        });
        bottom.addView(test);

        TextView save = Ui.primaryButton(context, "保存设置");
        save.setPadding(0, Ui.dp(context, 13), 0, Ui.dp(context, 13));
        save.setLayoutParams(new LinearLayout.LayoutParams(
                0, ViewGroup.LayoutParams.WRAP_CONTENT, 1.25f));
        save.setOnClickListener(new OnClickListener() {
            @Override
            public void onClick(View v) {
                saveAll();
            }
        });
        bottom.addView(save);

        addView(bottom);

        reload();
    }

    /** 用当前输入框里的地址/Key 打一次 /models，不改动已保存的设置。 */
    private void probe() {
        ChatClient.Config cfg = new ChatClient.Config();
        cfg.baseUrl = baseUrl.getText().toString().trim();
        cfg.apiKey = apiKey.getText().toString().trim();
        String text = "正在连接…";
        status.setTextColor(Ui.MUTED);
        status.setText(text);
        new ChatClient().probe(cfg, new ChatClient.Probe() {
            @Override
            public void onResult(boolean ok, String message) {
                status.setTextColor(ok ? Ui.OK : Ui.DANGER);
                status.setText(message);
            }
        });
    }

    // ------------------------------------------------------------------
    private LinearLayout card(Context c, String title) {
        LinearLayout card = Ui.column(c);
        card.setBackground(Ui.glassCard(20, c));
        card.setElevation(Ui.dp(c, 2));
        card.setPadding(Ui.dp(c, 16), Ui.dp(c, 15), Ui.dp(c, 16), Ui.dp(c, 16));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.bottomMargin = Ui.dp(c, 12);
        card.setLayoutParams(lp);

        int res = R.drawable.ic_settings;
        if (title.contains("模型")) res = R.drawable.ic_spark;
        else if (title.contains("聊天")) res = R.drawable.ic_chat;
        else if (title.contains("电脑")) res = R.drawable.ic_pc;
        else if (title.contains("数据")) res = R.drawable.ic_memory;

        LinearLayout head = Ui.row(c);
        LinearLayout badge = new LinearLayout(c);
        badge.setGravity(Gravity.CENTER);
        badge.setBackground(Ui.round(0x14FFFFFF, 99, Ui.BORDER_SOFT, 0.8f, c));
        badge.addView(Ui.icon(c, res, Ui.ACCENT, 15));
        head.addView(badge, new LinearLayout.LayoutParams(
                Ui.dp(c, 28), Ui.dp(c, 28)));
        TextView t = Ui.text(c, title, Ui.TEXT, 13, true);
        LinearLayout.LayoutParams tLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        tLp.leftMargin = Ui.dp(c, 9);
        head.addView(t, tLp);
        LinearLayout.LayoutParams headLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        headLp.bottomMargin = Ui.dp(c, 10);
        card.addView(head, headLp);
        return card;
    }

    private TextView label(Context c, String text) {
        TextView t = Ui.text(c, text, Ui.FAINT, 11, false);
        t.setPadding(0, Ui.dp(c, 11), 0, Ui.dp(c, 5));
        return t;
    }

    private EditText field(Context c, String hint, boolean secret) {
        EditText e = new EditText(c);
        e.setHint(hint);
        e.setHintTextColor(Ui.FAINT);
        e.setTextColor(Ui.TEXT);
        e.setTextSize(13.5f);
        e.setSingleLine(true);
        e.setBackground(Ui.round(0x14FFFFFF, 12, Ui.BORDER_SOFT, 0.8f, c));
        e.setPadding(Ui.dp(c, 13), Ui.dp(c, 11), Ui.dp(c, 13), Ui.dp(c, 11));
        e.setInputType(InputType.TYPE_CLASS_TEXT
                | (secret ? InputType.TYPE_TEXT_VARIATION_PASSWORD : 0));
        return e;
    }

    private LinearLayout numberBox(Context c, String title, EditText e) {
        LinearLayout box = Ui.column(c);
        box.addView(label(c, title));
        e.setInputType(InputType.TYPE_CLASS_NUMBER | InputType.TYPE_NUMBER_FLAG_DECIMAL);
        box.addView(e);
        return box;
    }

    // ------------------------------------------------------------------
    public void reload() {
        baseUrl.setText(ZfApp.prefs.getString(ZfApp.P_BASE_URL, "https://api.deepseek.com/v1"));
        apiKey.setText(ZfApp.prefs.getString(ZfApp.P_API_KEY, ""));
        model.setText(ZfApp.prefs.getString(ZfApp.P_MODEL, "deepseek-chat"));
        temperature.setText(String.valueOf(ZfApp.prefs.getFloat(ZfApp.P_TEMP, 0.8f)));
        history.setText(String.valueOf(ZfApp.prefs.getInt(ZfApp.P_HISTORY, 24)));
        maxTokens.setText(String.valueOf(ZfApp.prefs.getInt(ZfApp.P_MAX_TOKENS, 0)));
        extra.setText(ZfApp.prefs.getString(ZfApp.P_EXTRA_PROMPT, ""));
        autoRead.setChecked(ZfApp.prefs.getBoolean(ZfApp.P_AUTO_READ, false));
        status.setText(ZfApp.configured()
                ? "已配置 · " + model.getText().toString()
                : "还没填 API Key，聊天会一直提示去配置");
        status.setTextColor(ZfApp.configured() ? Ui.OK : Ui.MUTED);
    }

    private void saveAll() {
        String url = baseUrl.getText().toString().trim();
        String key = apiKey.getText().toString().trim();
        String m = model.getText().toString().trim();
        if (url.isEmpty()) {
            host.toast("服务地址不能为空");
            return;
        }
        if (m.isEmpty()) {
            host.toast("模型名不能为空");
            return;
        }
        double t = parseDouble(temperature.getText().toString(), 0.8);
        t = Math.max(0, Math.min(2, t));
        int h = (int) parseDouble(history.getText().toString(), 24);
        h = Math.max(4, Math.min(100, h));
        int mt = (int) parseDouble(maxTokens.getText().toString(), 0);

        ZfApp.prefs.edit()
                .putString(ZfApp.P_BASE_URL, url)
                .putString(ZfApp.P_API_KEY, key)
                .putString(ZfApp.P_MODEL, m)
                .putFloat(ZfApp.P_TEMP, (float) t)
                .putInt(ZfApp.P_HISTORY, h)
                .putInt(ZfApp.P_MAX_TOKENS, Math.max(0, mt))
                .putString(ZfApp.P_EXTRA_PROMPT, extra.getText().toString())
                .putBoolean(ZfApp.P_AUTO_READ, autoRead.isChecked())
                .apply();
        reload();
        host.toast("已保存");
    }

    private static double parseDouble(String s, double fallback) {
        try {
            return Double.parseDouble(s.trim());
        } catch (Exception e) {
            return fallback;
        }
    }

    /** 把当前角色的对话导成纯文本，走系统分享（微信/邮件/发给自己）。 */
    private void exportChat() {
        long id = host.currentCharacterId();
        Store.Character ch = ZfApp.store.character(id);
        if (ch == null) {
            host.toast("先选一个角色");
            return;
        }
        List<Store.Message> all = ZfApp.store.messages(id, 0);
        if (all.isEmpty()) {
            host.toast("这个角色还没有聊天记录");
            return;
        }
        StringBuilder sb = new StringBuilder();
        sb.append("ZF AI · ").append(ch.name).append("\n\n");
        for (Store.Message m : all) {
            sb.append("user".equals(m.role) ? "我" : ch.name).append("：")
                    .append(m.content).append("\n\n");
        }
        Intent intent = new Intent(Intent.ACTION_SEND);
        intent.setType("text/plain");
        intent.putExtra(Intent.EXTRA_SUBJECT, ch.name + " 的聊天记录");
        intent.putExtra(Intent.EXTRA_TEXT, sb.toString());
        try {
            getContext().startActivity(Intent.createChooser(intent, "导出聊天记录"));
        } catch (Exception e) {
            host.toast("没有可以接收文本的应用");
        }
    }

    /** 检查更新的结果对话框：有新版本给下载按钮，其余情况给发布页入口。 */
    private void showUpdateResult(final UpdateChecker.Info info) {
        AlertDialog.Builder b = Ui.dialog(getContext());
        if (info.state == UpdateChecker.STATE_UPDATE) {
            StringBuilder msg = new StringBuilder();
            msg.append("当前版本 ").append(blank(info.current)).append(" → 最新 ")
                    .append(info.latest);
            if (info.notes != null && !info.notes.isEmpty()) {
                msg.append("\n\n").append(info.notes);
            }
            b.setTitle("发现新版本 " + info.latest);
            b.setMessage(msg.toString());
            b.setNegativeButton("稍后", null);
            b.setPositiveButton("去下载", new DialogInterface.OnClickListener() {
                @Override
                public void onClick(DialogInterface d, int which) {
                    openUrl(info.downloadUrl);
                }
            });
        } else if (info.state == UpdateChecker.STATE_LATEST) {
            b.setTitle("已是最新版本");
            b.setMessage("当前 " + blank(info.current) + " 已经是最新版本。\n\n来源："
                    + sourceLabel(info.source));
            b.setNegativeButton("关闭", null);
            b.setPositiveButton("打开发布页", new DialogInterface.OnClickListener() {
                @Override
                public void onClick(DialogInterface d, int which) {
                    openUrl(UpdateChecker.RELEASES_PAGE);
                }
            });
        } else if (info.state == UpdateChecker.STATE_NO_ANDROID) {
            b.setTitle("GitHub 上还没有安卓安装包");
            b.setMessage("仓库里的 Release 目前只有桌面版。等发布安卓版"
                    + "（tag 带 android、资产里放 .apk）后，这里就能检测到。");
            b.setNegativeButton("关闭", null);
            b.setPositiveButton("打开发布页", new DialogInterface.OnClickListener() {
                @Override
                public void onClick(DialogInterface d, int which) {
                    openUrl(UpdateChecker.RELEASES_PAGE);
                }
            });
        } else {
            b.setTitle("检查更新失败");
            b.setMessage(info.error == null || info.error.isEmpty()
                    ? "网络不可用，稍后再试" : info.error);
            b.setNegativeButton("关闭", null);
            b.setPositiveButton("打开发布页", new DialogInterface.OnClickListener() {
                @Override
                public void onClick(DialogInterface d, int which) {
                    openUrl(UpdateChecker.RELEASES_PAGE);
                }
            });
        }
        b.show();
    }

    private static String blank(String s) {
        return s == null || s.isEmpty() ? "未知" : s;
    }

    private static String sourceLabel(String source) {
        if ("api".equals(source)) return "GitHub API";
        if ("atom".equals(source)) return "发布页（API 限流兜底）";
        return "GitHub";
    }

    private void openUrl(String url) {
        if (url == null || url.trim().isEmpty()) {
            host.toast("没有可打开的链接");
            return;
        }
        try {
            Intent intent = new Intent(Intent.ACTION_VIEW, android.net.Uri.parse(url.trim()));
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            getContext().startActivity(intent);
        } catch (Exception e) {
            host.toast("没有可以打开链接的应用");
        }
    }

    private void presets() {
        final String[] names = {"DeepSeek", "OpenAI", "Kimi (Moonshot)", "Ollama（本机）"};
        Ui.dialog(getContext())
                .setTitle("选择服务")
                .setItems(names, new DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(DialogInterface d, int which) {
                        if (which == 0) {
                            baseUrl.setText("https://api.deepseek.com/v1");
                            model.setText("deepseek-chat");
                        } else if (which == 1) {
                            baseUrl.setText("https://api.openai.com/v1");
                            model.setText("gpt-4o-mini");
                        } else if (which == 2) {
                            baseUrl.setText("https://api.moonshot.cn/v1");
                            model.setText("moonshot-v1-8k");
                        } else {
                            baseUrl.setText("http://192.168.0.100:11434/v1");
                            model.setText("qwen2.5:3b");
                            apiKey.setText("ollama");
                        }
                        host.toast("地址和模型已填好，云端服务还要填自己的 Key");
                    }
                })
                .show();
    }
}
