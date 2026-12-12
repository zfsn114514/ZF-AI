package com.zfai.chat;

import android.app.AlertDialog;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.DialogInterface;
import android.os.Handler;
import android.os.Looper;
import android.text.TextUtils;
import android.util.Base64;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.BaseAdapter;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ListView;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.List;
import java.util.Locale;

/** 对话页：本地存储 + 直连模型，流式逐字。 */
public class ChatView extends LinearLayout {

    private static final int PAGE = 50;

    public interface Host {
        long currentCharacterId();

        void setCurrentCharacter(long id);

        void goChat();

        void goCharacters();

        void goSettings();

        void onCharactersChanged();

        void listen(MainActivity.VoiceResult cb);

        void pickImage(ImageResult cb);

        void toast(String s);

        void confirm(String title, String message, Runnable onYes);

        void openPc();
    }

    public interface ImageResult {
        void onImage(android.net.Uri uri);
    }

    private final Host host;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final ChatClient client = new ChatClient();
    private final SimpleDateFormat clock = new SimpleDateFormat("HH:mm", Locale.getDefault());

    private final TextView nameView;
    private final TextView subView;
    private final TextView avatar;
    private final TextView hintBar;
    private final TextView statusLine;
    private final ListView list;
    private final LinearLayout emptyView;
    private final TextView emptyText;
    private final EditText input;
    private final FrameLayout sendBtn;
    private final android.widget.ImageView sendIcon;
    private final LinearLayout previewBox;
    private final ImageView previewImage;
    private final ChatAdapter adapter = new ChatAdapter();
    private final List<Store.Message> data = new ArrayList<>();

    private Store.Character character;
    private boolean generating;
    private Store.Message streamMsg;
    private StringBuilder streamBuf;
    private long lastNotify;
    private boolean follow = true;
    private String pendingImagePath;
    private boolean imageBusy;
    private boolean hasMore;
    private boolean loadingOlder;
    /** 每次发送 +1：停止或切换角色后，旧请求回来的分片一律丢弃。 */
    private long streamSeq = 0;

    public ChatView(Context context, Host host) {
        super(context);
        this.host = host;
        setOrientation(VERTICAL);
        setBackgroundColor(0x00000000);

        // ---- 顶栏 ----
        LinearLayout header = Ui.row(context);
        header.setPadding(Ui.dp(context, 16), Ui.dp(context, 11),
                Ui.dp(context, 12), Ui.dp(context, 7));
        header.setBackgroundColor(0x00000000);

        FrameLayout avatarWrap = new FrameLayout(context);
        avatar = Ui.avatar(context, "ZF", 40);
        FrameLayout.LayoutParams avLp = new FrameLayout.LayoutParams(
                Ui.dp(context, 40), Ui.dp(context, 40));
        avLp.gravity = Gravity.CENTER;
        avatarWrap.addView(avatar, avLp);
        View online = new View(context);
        online.setBackground(Ui.round(Ui.OK, 99, Ui.BG, 2, context));
        FrameLayout.LayoutParams dotLp = new FrameLayout.LayoutParams(
                Ui.dp(context, 10), Ui.dp(context, 10));
        dotLp.gravity = Gravity.BOTTOM | Gravity.END;
        avatarWrap.addView(online, dotLp);
        header.addView(avatarWrap, new LinearLayout.LayoutParams(
                Ui.dp(context, 44), Ui.dp(context, 44)));

        LinearLayout titleBox = Ui.column(context);
        LinearLayout.LayoutParams titleLp = new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        titleLp.leftMargin = Ui.dp(context, 12);
        titleBox.setLayoutParams(titleLp);
        nameView = Ui.text(context, "ZF", Ui.TEXT, 18, true);
        subView = Ui.text(context, "", Ui.MUTED, 11.5f, false);
        subView.setSingleLine(true);
        subView.setEllipsize(android.text.TextUtils.TruncateAt.END);
        titleBox.addView(nameView);
        titleBox.addView(subView, Ui.lp(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT, 3, context));
        header.addView(titleBox);

        LinearLayout menu = Ui.iconButton(context, R.drawable.ic_more, Ui.MUTED,
                0x14FFFFFF, 36, 17);
        menu.setOnClickListener(new OnClickListener() {
            @Override
            public void onClick(View v) {
                openMenu();
            }
        });
        header.addView(menu);

        LinearLayout.LayoutParams headerLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        header.setLayoutParams(headerLp);
        addView(header);

        hintBar = Ui.text(context, "还没配置模型 · 点这里填入接口和 Key", 0xFFFFD8B0, 11.5f, true);
        hintBar.setBackground(Ui.round(0x18FFB27A, 13, 0x44FFB27A, 0.8f, context));
        hintBar.setPadding(Ui.dp(context, 14), Ui.dp(context, 9),
                Ui.dp(context, 14), Ui.dp(context, 9));
        hintBar.setGravity(Gravity.CENTER_VERTICAL);
        hintBar.setClickable(true);
        hintBar.setOnClickListener(new OnClickListener() {
            @Override
            public void onClick(View v) {
                host.goSettings();
            }
        });
        LinearLayout.LayoutParams hintLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        hintLp.setMargins(Ui.dp(context, 16), 0, Ui.dp(context, 16), Ui.dp(context, 6));
        hintBar.setLayoutParams(hintLp);
        hintBar.setVisibility(GONE);
        addView(hintBar);

        // ---- 消息区 ----
        FrameLayout stage = new FrameLayout(context);
        addView(stage, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));

        list = new ListView(context);
        list.setBackgroundColor(0x00000000);
        list.setDivider(null);
        list.setDividerHeight(0);
        list.setVerticalScrollBarEnabled(false);
        list.setPadding(Ui.dp(context, 14), Ui.dp(context, 8),
                Ui.dp(context, 14), Ui.dp(context, 10));
        list.setClipToPadding(false);
        list.setAdapter(adapter);
        stage.addView(list, Ui.matchMatch());

        emptyView = Ui.column(context);
        emptyView.setGravity(Gravity.CENTER);
        emptyView.setVisibility(GONE);
        LinearLayout.LayoutParams emptyLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT);
        emptyView.setLayoutParams(emptyLp);

        TextView badge = Ui.text(context, "Z", 0xFF07111A, 34, true);
        badge.setGravity(Gravity.CENTER);
        FrameLayout orb = new FrameLayout(context);
        LinearLayout.LayoutParams orbLp = new LinearLayout.LayoutParams(
                Ui.dp(context, 118), Ui.dp(context, 118));
        orb.setLayoutParams(orbLp);

        View halo = new View(context);
        halo.setBackground(Ui.gradCircle(0x3A6EE7C7, 0x2AB28DFF));
        FrameLayout.LayoutParams haloLp = new FrameLayout.LayoutParams(
                Ui.dp(context, 118), Ui.dp(context, 118));
        haloLp.gravity = Gravity.CENTER;
        orb.addView(halo, haloLp);

        View ring = new View(context);
        ring.setBackground(Ui.round(0x00000000, 99, 0x2EFFFFFF, 0.8f, context));
        FrameLayout.LayoutParams ringLp = new FrameLayout.LayoutParams(
                Ui.dp(context, 94), Ui.dp(context, 94));
        ringLp.gravity = Gravity.CENTER;
        orb.addView(ring, ringLp);

        FrameLayout.LayoutParams badgeLp = new FrameLayout.LayoutParams(
                Ui.dp(context, 76), Ui.dp(context, 76));
        badgeLp.gravity = Gravity.CENTER;
        badge.setBackground(Ui.gradCircle(Ui.GRAD_A, Ui.GRAD_C));
        badge.setElevation(Ui.dp(context, 6));
        orb.addView(badge, badgeLp);
        emptyView.addView(orb);

        TextView emptyTitle = Ui.text(context, "ZF AI", Ui.TEXT, 20, true);
        emptyTitle.setGravity(Gravity.CENTER);
        emptyTitle.setPadding(0, Ui.dp(context, 18), 0, 0);
        emptyView.addView(emptyTitle);

        emptyText = Ui.text(context, "", Ui.MUTED, 13, false);
        emptyText.setGravity(Gravity.CENTER);
        emptyText.setPadding(Ui.dp(context, 40), Ui.dp(context, 8),
                Ui.dp(context, 40), 0);
        emptyText.setLineSpacing(Ui.dp(context, 3), 1f);
        emptyView.addView(emptyText);

        TextView emptyTag = Ui.pill(context, "本机直连 · 数据只在这台手机", Ui.FAINT);
        LinearLayout.LayoutParams tagLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        tagLp.topMargin = Ui.dp(context, 14);
        emptyView.addView(emptyTag, tagLp);

        stage.addView(emptyView, Ui.matchMatch());

        // ---- 状态行 ----
        statusLine = Ui.text(context, "", Ui.MUTED, 12, false);
        statusLine.setPadding(Ui.dp(context, 20), 0, Ui.dp(context, 20), Ui.dp(context, 4));
        statusLine.setVisibility(GONE);
        addView(statusLine, Ui.matchWrap());

        // ---- 输入区 ----
        LinearLayout card = Ui.column(context);
        card.setBackground(Ui.round(0xE60C111A, 22, Ui.BORDER, 0.8f, context));
        card.setElevation(Ui.dp(context, 10));
        LinearLayout.LayoutParams cardLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        cardLp.setMargins(Ui.dp(context, 12), 0, Ui.dp(context, 12), Ui.dp(context, 10));
        card.setLayoutParams(cardLp);
        card.setPadding(Ui.dp(context, 16), Ui.dp(context, 6),
                Ui.dp(context, 8), Ui.dp(context, 8));

        input = new EditText(context);
        input.setHint("说点什么…");
        input.setHintTextColor(Ui.FAINT);
        input.setTextColor(Ui.TEXT);
        input.setTextSize(15);
        input.setBackgroundColor(0x00000000);
        input.setMinLines(1);
        input.setMaxLines(5);
        input.setPadding(Ui.dp(context, 2), Ui.dp(context, 8),
                Ui.dp(context, 2), Ui.dp(context, 6));
        card.addView(input, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        previewBox = Ui.row(context);
        previewBox.setVisibility(GONE);
        previewBox.setPadding(0, Ui.dp(context, 6), Ui.dp(context, 6), Ui.dp(context, 6));
        previewImage = new ImageView(context);
        previewImage.setScaleType(ImageView.ScaleType.CENTER_CROP);
        previewImage.setBackground(Ui.round(0x14FFFFFF, 12, Ui.BORDER_SOFT, 0.8f, context));
        previewImage.setClipToOutline(true);
        previewBox.addView(previewImage, new LinearLayout.LayoutParams(
                Ui.dp(context, 54), Ui.dp(context, 54)));
        TextView attached = Ui.text(context, "图片已附加", Ui.TEXT_2, 12, false);
        attached.setPadding(Ui.dp(context, 10), 0, 0, 0);
        previewBox.addView(attached, new LinearLayout.LayoutParams(
                0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        TextView removeImage = Ui.text(context, "移除", Ui.DANGER, 12, false);
        removeImage.setPadding(Ui.dp(context, 8), Ui.dp(context, 8),
                Ui.dp(context, 8), Ui.dp(context, 8));
        removeImage.setClickable(true);
        removeImage.setOnClickListener(new OnClickListener() {
            @Override
            public void onClick(View v) {
                clearPendingImage(true);
            }
        });
        previewBox.addView(removeImage);
        card.addView(previewBox);

        LinearLayout tools = Ui.row(context);
        tools.setPadding(0, 0, 0, 0);

        LinearLayout mic = Ui.iconButton(context, R.drawable.ic_mic, Ui.MUTED,
                0x14FFFFFF, 36, 18);
        mic.setOnClickListener(new OnClickListener() {
            @Override
            public void onClick(View v) {
                host.listen(new MainActivity.VoiceResult() {
                    @Override
                    public void onText(String text) {
                        if (text != null && !text.isEmpty()) {
                            input.setText(text);
                            input.setSelection(text.length());
                        }
                    }
                });
            }
        });
        tools.addView(mic);

        LinearLayout image = Ui.iconButton(context, R.drawable.ic_image, Ui.MUTED,
                0x14FFFFFF, 36, 18);
        LinearLayout.LayoutParams imageLp = new LinearLayout.LayoutParams(
                Ui.dp(context, 36), Ui.dp(context, 36));
        imageLp.leftMargin = Ui.dp(context, 8);
        image.setLayoutParams(imageLp);
        image.setOnClickListener(new OnClickListener() {
            @Override
            public void onClick(View v) {
                if (imageBusy) {
                    host.toast("图片还在处理中");
                    return;
                }
                host.pickImage(new ImageResult() {
                    @Override
                    public void onImage(android.net.Uri uri) {
                        attachImage(uri);
                    }
                });
            }
        });
        tools.addView(image);

        LinearLayout read = Ui.iconButton(context, R.drawable.ic_speaker, Ui.MUTED,
                0x14FFFFFF, 36, 18);
        LinearLayout.LayoutParams readLp = new LinearLayout.LayoutParams(
                Ui.dp(context, 36), Ui.dp(context, 36));
        readLp.leftMargin = Ui.dp(context, 8);
        read.setLayoutParams(readLp);
        read.setOnClickListener(new OnClickListener() {
            @Override
            public void onClick(View v) {
                speakLatest();
            }
        });
        tools.addView(read);

        tools.addView(new View(context), new LinearLayout.LayoutParams(0, 1, 1f));

        sendBtn = new FrameLayout(context);
        sendBtn.setBackground(Ui.gradCircle(Ui.GRAD_A, Ui.GRAD_C));
        sendBtn.setElevation(Ui.dp(context, 5));
        sendBtn.setClickable(true);
        sendIcon = Ui.icon(context, R.drawable.ic_send, Ui.ON_ACCENT, 20);
        FrameLayout.LayoutParams iconLp = new FrameLayout.LayoutParams(
                Ui.dp(context, 20), Ui.dp(context, 20));
        iconLp.gravity = Gravity.CENTER;
        sendBtn.addView(sendIcon, iconLp);
        sendBtn.setOnClickListener(new OnClickListener() {
            @Override
            public void onClick(View v) {
                if (generating) {
                    stop();
                } else {
                    send();
                }
            }
        });
        Ui.pressable(sendBtn, 0x33FFFFFF);
        tools.addView(sendBtn, new LinearLayout.LayoutParams(
                Ui.dp(context, 46), Ui.dp(context, 46)));

        card.addView(tools, Ui.matchWrap());
        addView(card);

        list.setOnScrollListener(new android.widget.AbsListView.OnScrollListener() {
            @Override
            public void onScrollStateChanged(android.widget.AbsListView view, int state) {
            }

            @Override
            public void onScroll(android.widget.AbsListView view, int first, int visible,
                                 int total) {
                follow = first + visible >= total - 1;
                if (first == 0 && hasMore && !loadingOlder && list.getChildCount() > 0) {
                    loadOlder();
                }
            }
        });
    }

    /** 滑到顶部时补一页旧消息，并保持当前可见位置不跳。 */
    private void loadOlder() {
        if (character == null || data.isEmpty() || !hasMore || loadingOlder) return;
        loadingOlder = true;
        int first = list.getFirstVisiblePosition();
        View topView = list.getChildAt(0);
        int top = topView == null ? 0 : topView.getTop();
        long before = data.get(0).id;
        List<Store.Message> older = ZfApp.store.messagesBefore(character.id, before, PAGE);
        if (older.isEmpty()) {
            hasMore = false;
            loadingOlder = false;
            return;
        }
        data.addAll(0, older);
        hasMore = older.size() >= PAGE && ZfApp.store.hasOlder(character.id, older.get(0).id);
        adapter.notifyDataSetChanged();
        list.setSelectionFromTop(first + older.size(), top);
        loadingOlder = false;
    }

    // ------------------------------------------------------------------
    // 数据
    // ------------------------------------------------------------------
    public void reload() {
        if (generating) {
            streamSeq++;
            client.cancel();
            generating = false;
            streamMsg = null;
            streamBuf = null;
            updateSendButton();
        }
        character = ZfApp.store.character(host.currentCharacterId());
        if (character == null) {
            nameView.setText("ZF AI");
            subView.setText("还没有角色");
            avatar.setText("Z");
            data.clear();
            adapter.notifyDataSetChanged();
            hasMore = false;
            updateEmpty();
            return;
        }
        nameView.setText(character.name);
        subView.setText(TextUtils.isEmpty(character.tagline)
                ? ZfApp.config().model : character.tagline);
        input.setHint("和 " + character.name + " 说点什么…");
        avatar.setText(Ui.initial(character.name));
        int tint = Ui.avatarColor(character.name);
        avatar.setBackground(Ui.gradCircle(tint, Ui.mix(tint, 0xFFFFFFFF, 0.28f)));

        data.clear();
        data.addAll(ZfApp.store.messages(character.id, PAGE));
        hasMore = data.size() >= PAGE && ZfApp.store.hasOlder(character.id, data.get(0).id);
        loadingOlder = false;

        // 新角色第一次进来：把开场白落库，省得对话区一片空白
        if (data.isEmpty() && !TextUtils.isEmpty(character.greeting)) {
            Store.Message g = new Store.Message();
            g.characterId = character.id;
            g.role = "assistant";
            g.content = character.greeting;
            ZfApp.store.insertMessage(g);
            data.add(g);
        }
        adapter.notifyDataSetChanged();
        updateEmpty();
        updateHint();
        scrollToBottom(true);
    }

    public void onShown() {
        if (character == null || character.id != host.currentCharacterId()) {
            reload();
        } else {
            updateHint();
        }
    }

    private void updateEmpty() {
        boolean empty = data.isEmpty();
        emptyView.setVisibility(empty ? VISIBLE : GONE);
        emptyText.setText(character == null
                ? "先去「角色」建一个角色"
                : "和 " + character.name + " 说第一句话吧");
    }

    private void updateHint() {
        hintBar.setVisibility(ZfApp.configured() ? GONE : VISIBLE);
    }

    private void attachImage(final android.net.Uri uri) {
        imageBusy = true;
        host.toast("正在处理图片…");
        new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    final String path = ImageStore.save(getContext(), uri);
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            imageBusy = false;
                            clearPendingImage(true);
                            pendingImagePath = path;
                            previewImage.setImageBitmap(ImageStore.loadThumb(path));
                            previewBox.setVisibility(VISIBLE);
                        }
                    });
                } catch (final Exception e) {
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            imageBusy = false;
                            host.toast("图片处理失败：" + e.getMessage());
                        }
                    });
                }
            }
        }, "zfai-image").start();
    }

    private void clearPendingImage(boolean deleteFile) {
        if (deleteFile && pendingImagePath != null) {
            ImageStore.delete(getContext(), pendingImagePath);
        }
        pendingImagePath = null;
        previewBox.setVisibility(GONE);
        previewImage.setImageDrawable(null);
    }

    // ------------------------------------------------------------------
    // 发送
    // ------------------------------------------------------------------
    private void send() {
        if (generating) return;
        final String text = input.getText().toString().trim();
        final String imagePath = pendingImagePath;
        if (text.isEmpty() && TextUtils.isEmpty(imagePath)) return;
        if (imageBusy) {
            host.toast("图片还在处理中，稍等");
            return;
        }
        if (character == null) {
            host.toast("先建一个角色");
            return;
        }
        if (!ZfApp.configured()) {
            host.toast("先去「设置」填 API Key");
            host.goSettings();
            return;
        }
        input.setText("");

        Speaker.get(getContext()).stop();
        Store.Message um = new Store.Message();
        um.characterId = character.id;
        um.role = "user";
        um.content = text;
        um.imagePath = imagePath == null ? "" : imagePath;
        ZfApp.store.insertMessage(um);
        data.add(um);
        pendingImagePath = null;
        previewBox.setVisibility(GONE);
        previewImage.setImageDrawable(null);

        Store.Message am = new Store.Message();
        am.characterId = character.id;
        am.role = "assistant";
        am.content = "";
        ZfApp.store.insertMessage(am);
        data.add(am);

        streamMsg = am;
        streamBuf = new StringBuilder();
        generating = true;
        final long seq = ++streamSeq;
        updateSendButton();
        statusLine.setVisibility(GONE);
        adapter.notifyDataSetChanged();
        updateEmpty();
        scrollToBottom(true);

        client.stream(ZfApp.config(), payload(), new ChatClient.Callback() {
            @Override
            public void onDelta(String delta) {
                if (seq != streamSeq || streamBuf == null) return;
                streamBuf.append(delta);
                streamMsg.content = streamBuf.toString();
                long now = System.currentTimeMillis();
                if (now - lastNotify > 50) {
                    lastNotify = now;
                    adapter.notifyDataSetChanged();
                    if (follow) list.setSelection(adapter.getCount() - 1);
                }
            }

            @Override
            public void onDone() {
                if (seq != streamSeq) return;
                finishStream(null);
            }

            @Override
            public void onError(String message) {
                if (seq != streamSeq) return;
                finishStream(message);
            }
        });
    }

    private void finishStream(String error) {
        generating = false;
        updateSendButton();
        if (streamMsg == null) return;
        String content = streamMsg.content == null ? "" : streamMsg.content;
        if (error != null) {
            content = error;
            streamMsg.error = true;
        } else if (content.trim().isEmpty()) {
            content = "（模型没有返回内容）";
            streamMsg.error = true;
        }
        streamMsg.content = content;
        ZfApp.store.updateMessage(streamMsg.id, content, streamMsg.error);
        adapter.notifyDataSetChanged();
        if (follow) list.setSelection(adapter.getCount() - 1);
        if (error == null && ZfApp.autoRead() && !streamMsg.error) {
            Speaker.get(getContext()).speak(plain(content),
                    character == null ? null : character.voice, null);
        }
        streamMsg = null;
        streamBuf = null;
    }

    private void stop() {
        streamSeq++;
        client.cancel();
        finishStream(null);
        statusLine.setText("已停止");
        statusLine.setVisibility(VISIBLE);
    }

    private void updateSendButton() {
        if (generating) {
            sendIcon.setImageResource(R.drawable.ic_stop);
            sendIcon.setColorFilter(0xFF2A1418);
            sendBtn.setBackground(Ui.circle(Ui.DANGER));
        } else {
            sendIcon.setImageResource(R.drawable.ic_send);
            sendIcon.setColorFilter(Ui.ON_ACCENT);
            sendBtn.setBackground(Ui.gradCircle(Ui.GRAD_A, Ui.GRAD_C));
        }
    }

    // ------------------------------------------------------------------
    private JSONArray payload() {
        JSONArray arr = new JSONArray();
        try {
            String sys = systemPrompt();
            if (!sys.isEmpty()) {
                arr.put(new JSONObject().put("role", "system").put("content", sys));
            }
            List<Store.Message> hist = ZfApp.store.messages(character.id, ZfApp.historyLimit());
            // 只带最近两张图，避免长对话把请求体撑得太大
            boolean[] withImage = new boolean[hist.size()];
            int imageBudget = 2;
            for (int i = hist.size() - 1; i >= 0 && imageBudget > 0; i--) {
                Store.Message m = hist.get(i);
                if (!TextUtils.isEmpty(m.imagePath)) {
                    withImage[i] = true;
                    imageBudget--;
                }
            }
            for (int i = 0; i < hist.size(); i++) {
                Store.Message m = hist.get(i);
                if (m.error) continue;
                String text = m.content == null ? "" : m.content.trim();
                String image = m.imagePath == null ? "" : m.imagePath;
                boolean imageOk = withImage[i] && !TextUtils.isEmpty(image);
                if (text.isEmpty() && !imageOk) continue;

                JSONObject msg = new JSONObject().put("role", m.role);
                String dataUrl = imageOk ? imageDataUrl(image) : null;
                if (dataUrl != null) {
                    JSONArray parts = new JSONArray();
                    if (!text.isEmpty()) {
                        parts.put(new JSONObject().put("type", "text").put("text", text));
                    }
                    parts.put(new JSONObject().put("type", "image_url")
                            .put("image_url", new JSONObject().put("url", dataUrl)));
                    msg.put("content", parts);
                } else {
                    msg.put("content", text);
                }
                arr.put(msg);
            }
        } catch (Exception ignored) {
        }
        return arr;
    }

    private static String imageDataUrl(String path) {
        try {
            File f = new File(path);
            if (!f.isFile() || f.length() <= 0) return null;
            try (FileInputStream in = new FileInputStream(f);
                 ByteArrayOutputStream out = new ByteArrayOutputStream()) {
                byte[] buf = new byte[8192];
                int n;
                while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
                return "data:image/jpeg;base64,"
                        + Base64.encodeToString(out.toByteArray(), Base64.NO_WRAP);
            }
        } catch (Exception e) {
            return null;
        }
    }

    private String systemPrompt() {
        StringBuilder sb = new StringBuilder();
        if (character != null && !TextUtils.isEmpty(character.persona)) {
            sb.append(character.persona.trim());
        }
        List<Store.Memory> mems = ZfApp.store.memories(character == null ? -1 : character.id);
        if (!mems.isEmpty()) {
            if (sb.length() > 0) sb.append("\n\n");
            sb.append("你记得这些事：");
            for (Store.Memory m : mems) {
                sb.append("\n- ").append(m.content);
            }
        }
        String extra = ZfApp.extraPrompt();
        if (!TextUtils.isEmpty(extra)) {
            if (sb.length() > 0) sb.append("\n\n");
            sb.append(extra.trim());
        }
        return sb.toString();
    }

    private static String plain(String s) {
        return s == null ? "" : s.replaceAll("<[^>]+>", "");
    }

    private void speakLatest() {
        for (int i = data.size() - 1; i >= 0; i--) {
            Store.Message m = data.get(i);
            if ("assistant".equals(m.role) && !TextUtils.isEmpty(m.content) && !m.error) {
                Speaker.get(getContext()).speak(plain(m.content),
                        character == null ? null : character.voice,
                        new Speaker.Listener() {
                            @Override
                            public void onError(String message) {
                                host.toast(message);
                            }
                        });
                return;
            }
        }
        host.toast("还没有可朗读的回复");
    }

    private void scrollToBottom(boolean force) {
        if (!force && !follow) return;
        ui.post(new Runnable() {
            @Override
            public void run() {
                if (adapter.getCount() > 0) {
                    list.setSelection(adapter.getCount() - 1);
                }
            }
        });
    }

    public boolean handleBack() {
        if (generating) {
            stop();
            return true;
        }
        return false;
    }

    // ------------------------------------------------------------------
    private void openMenu() {
        final String[] items = {"打开电脑版（网页）", "清空这段对话", "换个角色", "模型设置", "关于"};
        Ui.dialog(getContext())
                .setItems(items, new DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(DialogInterface d, int which) {
                        if (which == 0) {
                            host.openPc();
                        } else if (which == 1) {
                            host.confirm("清空对话", "这个角色的本地聊天记录会被删掉，不能恢复。",
                                    new Runnable() {
                                        @Override
                                        public void run() {
                                            if (character != null) {
                                                ZfApp.store.clearMessages(character.id);
                                            }
                                            reload();
                                        }
                                    });
                        } else if (which == 2) {
                            host.goCharacters();
                        } else if (which == 3) {
                            host.goSettings();
                        } else {
                            Ui.dialog(getContext())
                                    .setTitle("ZF AI  安卓版")
                                    .setMessage("版本 " + UpdateChecker.currentVersion(getContext()) + "\n\n两种用法：\n"
                                            + "· 直连模型：聊天记录、角色、记忆存在这台手机里，模型走你自己填的接口。\n"
                                            + "· 电脑版：打开桌面端自带的网页聊天，角色和历史都在电脑上。\n\n"
                                            + "两种数据互不同步。")
                                    .setPositiveButton("知道了", null)
                                    .show();
                        }
                    }
                })
                .show();
    }

    // ------------------------------------------------------------------
    // 列表
    // ------------------------------------------------------------------
    private class ChatAdapter extends BaseAdapter {

        @Override
        public int getCount() {
            return data.size();
        }

        @Override
        public Object getItem(int position) {
            return data.get(position);
        }

        @Override
        public long getItemId(int position) {
            return data.get(position).id;
        }

        @Override
        public int getViewTypeCount() {
            return 3;
        }

        @Override
        public int getItemViewType(int position) {
            Store.Message m = data.get(position);
            if (m.error) return 2;
            return "user".equals(m.role) ? 0 : 1;
        }

        @Override
        public View getView(int position, View convertView, ViewGroup parent) {
            Store.Message m = data.get(position);
            boolean mine = !m.error && "user".equals(m.role);
            Context c = getContext();
            Holder h;

            LinearLayout row = (LinearLayout) convertView;
            if (row == null) {
                row = Ui.row(c);
                row.setPadding(Ui.dp(c, 16), Ui.dp(c, 6), Ui.dp(c, 16), Ui.dp(c, 6));
                row.setLayoutParams(new android.widget.AbsListView.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

                h = new Holder();
                if (!mine) {
                    h.avatar = Ui.text(c, "Z", Ui.ON_ACCENT, 13, true);
                    h.avatar.setGravity(Gravity.CENTER);
                    int tint = Ui.avatarColor("ZF");
                    h.avatar.setBackground(Ui.gradCircle(tint,
                            Ui.mix(tint, 0xFFFFFFFF, 0.28f)));
                    LinearLayout.LayoutParams aLp = new LinearLayout.LayoutParams(
                            Ui.dp(c, 30), Ui.dp(c, 30));
                    aLp.rightMargin = Ui.dp(c, 9);
                    aLp.bottomMargin = Ui.dp(c, 2);
                    aLp.topMargin = Ui.dp(c, 2);
                    row.addView(h.avatar, aLp);
                }

                h.bubble = Ui.column(c);
                h.bubble.setPadding(Ui.dp(c, 14), Ui.dp(c, 9),
                        Ui.dp(c, 14), Ui.dp(c, 11));
                h.meta = Ui.text(c, "", Ui.FAINT, 9.5f, false);
                h.bubble.addView(h.meta);
                h.image = new ImageView(c);
                h.image.setAdjustViewBounds(true);
                h.image.setScaleType(ImageView.ScaleType.FIT_CENTER);
                h.image.setMaxHeight(Ui.dp(c, 280));
                h.image.setBackground(Ui.round(0x14FFFFFF, 12, Ui.BORDER_SOFT, 0.8f, c));
                h.image.setClipToOutline(true);
                h.image.setVisibility(GONE);
                LinearLayout.LayoutParams imgLp = new LinearLayout.LayoutParams(
                        Ui.dp(c, 200), ViewGroup.LayoutParams.WRAP_CONTENT);
                imgLp.topMargin = Ui.dp(c, 6);
                h.bubble.addView(h.image, imgLp);
                h.body = Ui.text(c, "", Ui.TEXT, 15, false);
                h.body.setLineSpacing(Ui.dp(c, 4), 1f);
                h.body.setPadding(0, Ui.dp(c, 4), 0, 0);
                h.bubble.addView(h.body);
                row.addView(h.bubble);
                row.setTag(h);
            } else {
                h = (Holder) row.getTag();
            }

            row.setGravity(mine ? (Gravity.END | Gravity.CENTER_VERTICAL)
                    : (Gravity.START | Gravity.CENTER_VERTICAL));

            if (h.avatar != null) {
                String who = character == null ? "Z" : character.name;
                h.avatar.setText(Ui.initial(who));
                int base = Ui.avatarColor(who);
                h.avatar.setBackground(Ui.gradCircle(base,
                        Ui.mix(base, 0xFFFFFFFF, 0.28f)));
            }

            int maxW = (int) (getResources().getDisplayMetrics().widthPixels * 0.80f)
                    - (mine ? 0 : Ui.dp(c, 40));
            h.body.setMaxWidth(maxW);
            h.meta.setMaxWidth(maxW);

            if (m.error) {
                h.bubble.setBackground(Ui.bubble(0x1FFF8FA3, 0x44FF8FA3, false,
                        18, 18, 18, 6, c));
                h.body.setTextColor(0xFFFFC9D1);
            } else if (mine) {
                h.bubble.setBackground(Ui.bubble(0, 0x4D7CB2FF, true, 18, 18, 6, 18, c));
                h.body.setTextColor(0xFFEAF1FF);
            } else {
                h.bubble.setBackground(Ui.bubble(0xCC0C111A, Ui.BORDER, false,
                        18, 18, 18, 6, c));
                h.body.setTextColor(Ui.TEXT);
            }

            String who = mine ? "你" : (character == null ? "AI" : character.name);
            String time = clock.format(new Date(m.createdAt));
            h.meta.setText(who + "  " + time);
            h.meta.setGravity(mine ? Gravity.END : Gravity.START);
            h.meta.setTextColor(mine ? 0xB3EAF1FF : Ui.FAINT);

            String text = m.content == null ? "" : m.content;
            boolean hasImage = !TextUtils.isEmpty(m.imagePath)
                    && new File(m.imagePath).isFile();
            if (hasImage) {
                android.graphics.Bitmap bmp = ImageStore.loadThumb(m.imagePath);
                if (bmp != null) {
                    h.image.setImageBitmap(bmp);
                    h.image.setVisibility(VISIBLE);
                    ViewGroup.LayoutParams ilp = h.image.getLayoutParams();
                    ilp.width = Math.min(maxW, Ui.dp(c, 220));
                    h.image.setLayoutParams(ilp);
                } else {
                    h.image.setVisibility(GONE);
                    h.image.setImageDrawable(null);
                }
            } else {
                h.image.setVisibility(GONE);
                h.image.setImageDrawable(null);
            }
            h.body.setVisibility(text.isEmpty() ? GONE : VISIBLE);

            boolean streaming = generating && streamMsg != null && m.id == streamMsg.id;
            String html = markdown(text);
            if (streaming) html = html + "<font color=\"#D9CCFF\">▍</font>";
            h.body.setText(Ui.html(html));

            final Store.Message mm = m;
            h.bubble.setOnLongClickListener(new OnLongClickListener() {
                @Override
                public boolean onLongClick(View v) {
                    messageMenu(mm);
                    return true;
                }
            });
            return row;
        }
    }

    private static class Holder {
        LinearLayout bubble;
        TextView meta;
        TextView body;
        ImageView image;
        TextView avatar;
    }

    private void messageMenu(final Store.Message m) {
        final String[] items = {"复制", "朗读", "删除这条"};
        Ui.dialog(getContext())
                .setItems(items, new DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(DialogInterface d, int which) {
                        if (which == 0) {
                            ClipboardManager cm = (ClipboardManager) getContext()
                                    .getSystemService(Context.CLIPBOARD_SERVICE);
                            String copy = TextUtils.isEmpty(m.content) ? "[图片]" : m.content;
                            cm.setPrimaryClip(ClipData.newPlainText("ZF AI", copy));
                            host.toast("已复制");
                        } else if (which == 1) {
                            if (TextUtils.isEmpty(m.content)) {
                                host.toast("这条消息没有可朗读的文字");
                            } else {
                                Speaker.get(getContext()).speak(plain(m.content),
                                        character == null ? null : character.voice,
                                        new Speaker.Listener() {
                                            @Override
                                            public void onError(String message) {
                                                host.toast(message);
                                            }
                                        });
                            }
                        } else {
                            ZfApp.store.deleteMessage(m.id);
                            reload();
                        }
                    }
                })
                .show();
    }

    /** 极简 Markdown → HTML：粗体、斜体、行内代码、代码块、换行。 */
    static String markdown(String src) {
        if (src == null) return "";
        String s = TextUtils.htmlEncode(src);
        s = s.replaceAll("(?s)```(.*?)```", "<pre>$1</pre>");
        s = s.replaceAll("`([^`\\n]+)`",
                "<font face=\"monospace\" color=\"#B7A6F0\">$1</font>");
        s = s.replaceAll("\\*\\*([^*\\n]+)\\*\\*", "<b>$1</b>");
        s = s.replaceAll("(?<!\\*)\\*([^*\\n]+)\\*(?!\\*)", "<i>$1</i>");
        s = s.replace("\n", "<br>");
        return s;
    }
}
