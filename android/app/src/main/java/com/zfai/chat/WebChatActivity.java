package com.zfai.chat;

import android.app.Activity;
import android.content.Intent;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;

/**
 * 电脑版：把桌面端自带的网页聊天（默认 8777 端口）装进 WebView。
 *
 * 角色、历史、记忆、模型全在电脑上，手机只是屏幕——和 1.0 的用法一致。
 * 页面本身不校验口令，口令是页内 JS 调接口时带的，所以打开时拼一次 ?token= 就够。
 */
public class WebChatActivity extends Activity {

    public static final String P_PC_URL = "pc_url";
    public static final String P_PC_TOKEN = "pc_token";
    public static final String DEFAULT_PC_URL = "192.168.0.100:8777";

    private static final int REQ_FILE = 9001;

    private WebView web;
    private ProgressBar bar;
    private TextView title;
    private TextView subTitle;
    private LinearLayout errorBox;
    private TextView errorText;
    private ValueCallback<Uri[]> pendingFiles;
    private String home = "";
    private String host = "";

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        String raw = ZfApp.prefs.getString(P_PC_URL, DEFAULT_PC_URL);
        String token = ZfApp.prefs.getString(P_PC_TOKEN, "");
        home = pageUrl(raw, token);
        host = hostOf(home);

        FrameLayout shell = new FrameLayout(this);
        shell.addView(new AuroraView(this), new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(0x00000000);
        shell.addView(root, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        root.addView(buildHeader());

        FrameLayout stage = new FrameLayout(this);
        stage.setLayoutParams(new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));

        web = new WebView(this);
        web.setBackgroundColor(Ui.BG);
        stage.addView(web, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        bar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        bar.setMax(100);
        bar.setVisibility(View.GONE);
        stage.addView(bar, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, Ui.dp(this, 3), Gravity.TOP));

        errorBox = buildError();
        stage.addView(errorBox, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        root.addView(stage);

        setContentView(shell);
        setupWeb();
        if (home.isEmpty()) {
            showError("还没填电脑地址", "去「设置 → 连接电脑」填上电脑的局域网地址，比如 " + DEFAULT_PC_URL);
        } else {
            web.loadUrl(home);
        }
    }

    // ------------------------------------------------------------------
    // 顶栏
    // ------------------------------------------------------------------
    private View buildHeader() {
        LinearLayout header = Ui.row(this);
        header.setBackground(Ui.round(0xE60C111A, 18, Ui.BORDER, 0.8f, this));
        header.setElevation(Ui.dp(this, 6));
        header.setGravity(Gravity.CENTER_VERTICAL);
        header.setPadding(Ui.dp(this, 7), Ui.dp(this, 7),
                Ui.dp(this, 7), Ui.dp(this, 7));

        LinearLayout.LayoutParams headerLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        headerLp.setMargins(Ui.dp(this, 10), Ui.dp(this, 8),
                Ui.dp(this, 10), Ui.dp(this, 4));
        header.setLayoutParams(headerLp);

        LinearLayout back = Ui.iconButton(this, R.drawable.ic_back, Ui.TEXT, 0, 38, 20);
        back.setBackground(Ui.round(0x14FFFFFF, 99, Ui.BORDER_SOFT, 0.8f, this));
        back.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                finish();
            }
        });
        header.addView(back);

        LinearLayout titles = Ui.column(this);
        LinearLayout.LayoutParams titlesLp = new LinearLayout.LayoutParams(
                0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        titlesLp.leftMargin = Ui.dp(this, 10);
        header.addView(titles, titlesLp);

        title = Ui.text(this, "电脑版", Ui.TEXT, 16, true);
        title.setSingleLine(true);
        titles.addView(title);
        subTitle = Ui.text(this, host.isEmpty() ? "未连接" : host, Ui.FAINT, 10.5f, false);
        subTitle.setSingleLine(true);
        subTitle.setPadding(0, Ui.dp(this, 2), 0, 0);
        titles.addView(subTitle);

        LinearLayout refresh = Ui.iconButton(this, R.drawable.ic_refresh, Ui.TEXT_2, 0, 36, 18);
        refresh.setBackground(Ui.round(0x14FFFFFF, 99, Ui.BORDER_SOFT, 0.8f, this));
        refresh.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                if (home.isEmpty()) {
                    showError("还没填电脑地址", "去「设置 → 连接电脑」填上电脑地址");
                    return;
                }
                errorBox.setVisibility(View.GONE);
                web.loadUrl(home);
            }
        });
        header.addView(refresh);

        LinearLayout open = Ui.iconButton(this, R.drawable.ic_open, Ui.TEXT_2, 0, 36, 18);
        open.setBackground(Ui.round(0x14FFFFFF, 99, Ui.BORDER_SOFT, 0.8f, this));
        LinearLayout.LayoutParams openLp = new LinearLayout.LayoutParams(
                Ui.dp(this, 36), Ui.dp(this, 36));
        openLp.leftMargin = Ui.dp(this, 6);
        open.setLayoutParams(openLp);
        open.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                if (home.isEmpty()) {
                    return;
                }
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(home)));
                } catch (Exception e) {
                    toast("没有可用的浏览器");
                }
            }
        });
        header.addView(open);

        return header;
    }

    private LinearLayout buildError() {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setGravity(Gravity.CENTER);
        box.setBackgroundColor(0x00000000);
        box.setPadding(Ui.dp(this, 24), Ui.dp(this, 24), Ui.dp(this, 24), Ui.dp(this, 24));
        box.setVisibility(View.GONE);

        LinearLayout card = Ui.column(this);
        card.setBackground(Ui.glassCard(24, this));
        card.setElevation(Ui.dp(this, 8));
        card.setPadding(Ui.dp(this, 24), Ui.dp(this, 26),
                Ui.dp(this, 24), Ui.dp(this, 24));
        card.setGravity(Gravity.CENTER_HORIZONTAL);
        box.addView(card, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        LinearLayout badge = new LinearLayout(this);
        badge.setGravity(Gravity.CENTER);
        badge.setBackground(Ui.grad3(0x556EE7C7, 0x557CB2FF, 0x55B28DFF, 99, this));
        badge.addView(Ui.icon(this, R.drawable.ic_pc, Ui.TEXT, 26));
        card.addView(badge, new LinearLayout.LayoutParams(
                Ui.dp(this, 64), Ui.dp(this, 64)));

        TextView head = Ui.text(this, "连不上电脑", Ui.TEXT, 17, true);
        head.setGravity(Gravity.CENTER);
        head.setPadding(0, Ui.dp(this, 16), 0, Ui.dp(this, 8));
        card.addView(head, Ui.matchWrap());

        errorText = Ui.text(this, "", Ui.MUTED, 12, false);
        errorText.setGravity(Gravity.CENTER);
        errorText.setLineSpacing(Ui.dp(this, 4), 1f);
        card.addView(errorText, Ui.matchWrap());

        TextView retry = Ui.primaryButton(this, "重新连接");
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.topMargin = Ui.dp(this, 20);
        retry.setLayoutParams(lp);
        retry.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                errorBox.setVisibility(View.GONE);
                if (!home.isEmpty()) {
                    web.loadUrl(home);
                }
            }
        });
        card.addView(retry);
        return box;
    }

    private void showError(String head, String detail) {
        errorText.setText(head + "\n\n" + detail
                + "\n\n检查：桌面端 ZF AI 已打开；设置里开了「允许局域网访问」；手机和电脑连同一个 Wi-Fi。");
        errorBox.setVisibility(View.VISIBLE);
    }

    // ------------------------------------------------------------------
    // WebView
    // ------------------------------------------------------------------
    private void setupWeb() {
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setDatabaseEnabled(true);
        s.setTextZoom(100);
        s.setUseWideViewPort(true);
        s.setLoadWithOverviewMode(false);
        s.setMediaPlaybackRequiresUserGesture(false);
        if (Build.VERSION.SDK_INT >= 21) {
            s.setMixedContentMode(WebSettings.MIXED_CONTENT_COMPATIBILITY_MODE);
        }
        if (Build.VERSION.SDK_INT >= 19) {
            WebView.setWebContentsDebuggingEnabled(false);
        }

        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView v, String url) {
                return openOutside(v, url);
            }

            @Override
            public void onPageFinished(WebView v, String url) {
                bar.setVisibility(View.GONE);
            }

            @Override
            public void onReceivedError(WebView v, WebResourceRequest req, WebResourceError err) {
                if (req.isForMainFrame()) {
                    bar.setVisibility(View.GONE);
                    showError("连不上 " + host, "错误：" + err.getDescription() + "（" + err.getErrorCode() + "）");
                }
            }
        });

        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public void onProgressChanged(WebView v, int progress) {
                if (progress >= 100) {
                    bar.setVisibility(View.GONE);
                } else {
                    bar.setVisibility(View.VISIBLE);
                    bar.setProgress(progress);
                }
            }

            @Override
            public boolean onShowFileChooser(WebView v, ValueCallback<Uri[]> cb,
                                             FileChooserParams params) {
                pendingFiles = cb;
                try {
                    startActivityForResult(params.createIntent(), REQ_FILE);
                    return true;
                } catch (Exception e) {
                    pendingFiles = null;
                    toast("打不开文件选择器");
                    return false;
                }
            }
        });
    }

    /** 页面里的外链（非电脑地址）交给系统浏览器，避免 WebView 里出不来。 */
    private boolean openOutside(WebView v, String url) {
        if (url == null) {
            return false;
        }
        if (url.startsWith("http://") || url.startsWith("https://")) {
            if (host.isEmpty() || url.contains(host)) {
                return false;
            }
            try {
                startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
            } catch (Exception ignored) {
            }
            return true;
        }
        return false;
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        if (requestCode == REQ_FILE) {
            if (pendingFiles != null) {
                pendingFiles.onReceiveValue(
                        WebChromeClient.FileChooserParams.parseResult(resultCode, data));
                pendingFiles = null;
            }
            return;
        }
        super.onActivityResult(requestCode, resultCode, data);
    }

    @Override
    public void onBackPressed() {
        if (web != null && web.canGoBack()) {
            web.goBack();
            return;
        }
        super.onBackPressed();
    }

    @Override
    protected void onDestroy() {
        if (web != null) {
            web.loadUrl("about:blank");
            web.destroy();
        }
        super.onDestroy();
    }

    private void toast(String text) {
        android.widget.Toast.makeText(this, text, android.widget.Toast.LENGTH_SHORT).show();
    }

    /** 从完整地址里取出 host[:port]，用来判断哪些链接算站内。 */
    static String hostOf(String url) {
        if (url == null) {
            return "";
        }
        int scheme = url.indexOf("://");
        int start = scheme < 0 ? 0 : scheme + 3;
        int slash = url.indexOf('/', start);
        return slash < 0 ? url.substring(start) : url.substring(start, slash);
    }

    /**
     * 把用户随手填的地址补成可打开的页面地址：
     * 缺协议补 http，缺端口补 8777，末尾拼口令。
     */
    static String pageUrl(String raw, String token) {
        String s = raw == null ? "" : raw.trim();
        if (s.isEmpty()) {
            return "";
        }
        if (!s.contains("://")) {
            s = "http://" + s;
        }
        int schemeEnd = s.indexOf("://") + 3;
        while (s.endsWith("/")) {
            s = s.substring(0, s.length() - 1);
        }
        int slash = s.indexOf('/', schemeEnd);
        String head = slash < 0 ? s : s.substring(0, slash);
        String hostPort = head.substring(schemeEnd);
        if (!hostPort.contains(":") && !hostPort.contains("]")) {
            head = head + ":8777";
        }
        String t = token == null ? "" : token.trim();
        return head + "/" + (t.isEmpty() ? "" : "?token=" + Uri.encode(t));
    }
}
