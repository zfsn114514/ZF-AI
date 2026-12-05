package com.zfai.chat;

import android.app.AlertDialog;
import android.content.Context;
import android.content.DialogInterface;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.BaseAdapter;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ListView;
import android.widget.TextView;

import java.util.ArrayList;
import java.util.List;

/** 记忆页：给当前角色攒下的"他记得的事"，聊天时自动拼进 system 提示。 */
public class MemoryView extends LinearLayout {

    private final ChatView.Host host;
    private final TextView title;
    private final TextView empty;
    private final ListView list;
    private final EditText input;
    private final Adapter adapter = new Adapter();
    private final List<Store.Memory> data = new ArrayList<>();

    public MemoryView(Context context, ChatView.Host host) {
        super(context);
        this.host = host;
        setOrientation(VERTICAL);
        setBackgroundColor(Ui.BG);

        title = Ui.text(context, "记忆", Ui.TEXT, 18, true);
        title.setPadding(Ui.dp(context, 16), Ui.dp(context, 12),
                Ui.dp(context, 16), Ui.dp(context, 4));
        addView(title, Ui.matchWrap());

        TextView tip = Ui.text(context,
                "写下的条目每次聊天都会带上，相当于他长期记得的事。",
                Ui.MUTED, 11, false);
        tip.setPadding(Ui.dp(context, 16), 0, Ui.dp(context, 16), Ui.dp(context, 10));
        addView(tip);

        android.widget.FrameLayout stage = new android.widget.FrameLayout(context);
        addView(stage, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));

        list = new ListView(context);
        list.setBackgroundColor(Ui.BG);
        list.setDivider(null);
        list.setDividerHeight(0);
        list.setVerticalScrollBarEnabled(false);
        list.setPadding(Ui.dp(context, 12), 0, Ui.dp(context, 12), Ui.dp(context, 8));
        list.setClipToPadding(false);
        list.setAdapter(adapter);
        stage.addView(list, Ui.matchMatch());

        empty = Ui.text(context, "还没有记忆。\n在上面写一条，比如「他喜欢喝冰美式」",
                Ui.MUTED, 13, false);
        empty.setGravity(Gravity.CENTER);
        empty.setVisibility(GONE);
        stage.addView(empty, Ui.matchMatch());

        LinearLayout bar = Ui.row(context);
        bar.setBackground(Ui.round(Ui.SURFACE, 18, Ui.BORDER, 1, context));
        LinearLayout.LayoutParams barLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        barLp.setMargins(Ui.dp(context, 10), 0, Ui.dp(context, 10), Ui.dp(context, 10));
        bar.setLayoutParams(barLp);
        bar.setPadding(Ui.dp(context, 10), Ui.dp(context, 6),
                Ui.dp(context, 6), Ui.dp(context, 6));

        input = new EditText(context);
        input.setHint("记一件事…");
        input.setHintTextColor(Ui.MUTED);
        input.setTextColor(Ui.TEXT);
        input.setTextSize(14);
        input.setBackgroundColor(0x00000000);
        input.setSingleLine(true);
        input.setPadding(Ui.dp(context, 6), Ui.dp(context, 8),
                Ui.dp(context, 6), Ui.dp(context, 8));
        bar.addView(input, new LinearLayout.LayoutParams(
                0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

        TextView add = Ui.text(context, "添加", Ui.ON_ACCENT, 14, true);
        add.setGravity(Gravity.CENTER);
        add.setBackground(Ui.round(Ui.ACCENT, 14, context));
        add.setPadding(Ui.dp(context, 16), Ui.dp(context, 8),
                Ui.dp(context, 16), Ui.dp(context, 8));
        add.setClickable(true);
        add.setOnClickListener(new OnClickListener() {
            @Override
            public void onClick(View v) {
                commit();
            }
        });
        bar.addView(add);

        addView(bar);
    }

    private void commit() {
        String text = input.getText().toString().trim();
        if (text.isEmpty()) return;
        long id = host.currentCharacterId();
        if (id <= 0) {
            host.toast("先建一个角色");
            return;
        }
        ZfApp.store.insertMemory(id, text);
        input.setText("");
        reload();
    }

    public void reload() {
        long id = host.currentCharacterId();
        Store.Character ch = ZfApp.store.character(id);
        title.setText(ch == null ? "记忆" : "记忆 · " + ch.name);
        data.clear();
        if (id > 0) data.addAll(ZfApp.store.memories(id));
        adapter.notifyDataSetChanged();
        empty.setVisibility(data.isEmpty() ? VISIBLE : GONE);
    }

    private class Adapter extends BaseAdapter {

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
        public View getView(int position, View convertView, ViewGroup parent) {
            Context c = getContext();
            LinearLayout row;
            TextView text;
            if (convertView == null) {
                row = Ui.row(c);
                row.setBackground(Ui.round(Ui.SURFACE, 12, c));
                row.setPadding(Ui.dp(c, 14), Ui.dp(c, 12),
                        Ui.dp(c, 12), Ui.dp(c, 12));

                View dot = new View(c);
                dot.setBackground(Ui.round(Ui.ACCENT, 3, c));
                row.addView(dot, new LinearLayout.LayoutParams(
                        Ui.dp(c, 6), Ui.dp(c, 6)));

                text = Ui.text(c, "", Ui.TEXT, 13, false);
                text.setLineSpacing(Ui.dp(c, 3), 1f);
                LinearLayout.LayoutParams tLp = new LinearLayout.LayoutParams(
                        0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
                tLp.leftMargin = Ui.dp(c, 10);
                row.addView(text, tLp);

                row.setTag(text);
            } else {
                row = (LinearLayout) convertView;
                text = (TextView) row.getTag();
            }

            final Store.Memory m = data.get(position);
            text.setText(m.content);

            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            lp.bottomMargin = Ui.dp(c, 8);
            row.setLayoutParams(lp);

            row.setOnLongClickListener(new OnLongClickListener() {
                @Override
                public boolean onLongClick(View v) {
                    askDelete(m);
                    return true;
                }
            });
            return row;
        }
    }

    private void askDelete(final Store.Memory m) {
        new AlertDialog.Builder(getContext())
                .setMessage("删掉这条记忆？\n\n" + m.content)
                .setNegativeButton("留着", null)
                .setPositiveButton("删除", new DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(DialogInterface d, int w) {
                        ZfApp.store.deleteMemory(m.id);
                        reload();
                    }
                })
                .show();
    }
}
