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
    private final TextView sub;
    private final TextView count;
    private final TextView empty;
    private final LinearLayout emptyBox;
    private final ListView list;
    private final EditText input;
    private final Adapter adapter = new Adapter();
    private final List<Store.Memory> data = new ArrayList<>();

    public MemoryView(Context context, ChatView.Host host) {
        super(context);
        this.host = host;
        setOrientation(VERTICAL);
        setBackgroundColor(0x00000000);

        LinearLayout header = Ui.row(context);
        header.setPadding(Ui.dp(context, 18), Ui.dp(context, 14),
                Ui.dp(context, 18), Ui.dp(context, 4));
        title = Ui.text(context, "记忆", Ui.TEXT, 22, true);
        header.addView(title, new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        count = Ui.pill(context, "0 条", Ui.MUTED);
        header.addView(count);
        addView(header, Ui.matchWrap());

        sub = Ui.text(context,
                "写下的条目每次聊天都会带上，相当于他长期记得的事",
                Ui.FAINT, 11, false);
        sub.setPadding(Ui.dp(context, 19), 0, Ui.dp(context, 19), Ui.dp(context, 10));
        addView(sub);

        android.widget.FrameLayout stage = new android.widget.FrameLayout(context);
        addView(stage, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));

        list = new ListView(context);
        list.setBackgroundColor(0x00000000);
        list.setDivider(null);
        list.setDividerHeight(0);
        list.setVerticalScrollBarEnabled(false);
        list.setPadding(Ui.dp(context, 16), Ui.dp(context, 2),
                Ui.dp(context, 16), Ui.dp(context, 12));
        list.setClipToPadding(false);
        list.setAdapter(adapter);
        stage.addView(list, Ui.matchMatch());

        emptyBox = Ui.column(context);
        emptyBox.setGravity(Gravity.CENTER);
        View orb = new View(context);
        orb.setBackground(Ui.gradCircle(0x3A6EE7C7, 0x24B28DFF));
        emptyBox.addView(orb, new LinearLayout.LayoutParams(
                Ui.dp(context, 78), Ui.dp(context, 78)));
        TextView emptyTitle = Ui.text(context, "还没有记忆", Ui.TEXT, 16, true);
        emptyTitle.setGravity(Gravity.CENTER);
        emptyTitle.setPadding(0, Ui.dp(context, 14), 0, 0);
        emptyBox.addView(emptyTitle);
        empty = Ui.text(context, "在下面写一条，比如「他喜欢喝冰美式」", Ui.FAINT, 12, false);
        empty.setGravity(Gravity.CENTER);
        empty.setPadding(Ui.dp(context, 30), Ui.dp(context, 6),
                Ui.dp(context, 30), 0);
        emptyBox.addView(empty);
        emptyBox.setVisibility(GONE);
        stage.addView(emptyBox, Ui.matchMatch());

        LinearLayout bar = Ui.row(context);
        bar.setBackground(Ui.round(0xE60C111A, 24, Ui.BORDER, 0.8f, context));
        bar.setElevation(Ui.dp(context, 8));
        LinearLayout.LayoutParams barLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        barLp.setMargins(Ui.dp(context, 12), 0, Ui.dp(context, 12), Ui.dp(context, 10));
        bar.setLayoutParams(barLp);
        bar.setPadding(Ui.dp(context, 15), Ui.dp(context, 5),
                Ui.dp(context, 5), Ui.dp(context, 5));

        input = new EditText(context);
        input.setHint("记一件事…");
        input.setHintTextColor(Ui.FAINT);
        input.setTextColor(Ui.TEXT);
        input.setTextSize(14);
        input.setBackgroundColor(0x00000000);
        input.setSingleLine(true);
        input.setPadding(Ui.dp(context, 2), Ui.dp(context, 9),
                Ui.dp(context, 2), Ui.dp(context, 9));
        bar.addView(input, new LinearLayout.LayoutParams(
                0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

        LinearLayout add = Ui.iconButton(context, R.drawable.ic_plus, Ui.ON_ACCENT,
                0, 40, 20);
        add.setBackground(Ui.grad3(Ui.GRAD_A, Ui.GRAD_B, Ui.GRAD_C, 99, context));
        add.setElevation(Ui.dp(context, 4));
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
        title.setText("记忆");
        sub.setText(ch == null
                ? "先选一个角色，再记下他长期记得的事"
                : "只属于 " + ch.name + " · 每次聊天都会带上");
        data.clear();
        if (id > 0) data.addAll(ZfApp.store.memories(id));
        count.setText(data.size() + " 条");
        adapter.notifyDataSetChanged();
        emptyBox.setVisibility(data.isEmpty() ? VISIBLE : GONE);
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
            TextView index;
            TextView text;
            if (convertView == null) {
                row = Ui.row(c);
                row.setBackground(Ui.glassCard(18, c));
                row.setPadding(Ui.dp(c, 14), Ui.dp(c, 14),
                        Ui.dp(c, 14), Ui.dp(c, 14));

                index = Ui.text(c, "01", Ui.ACCENT, 10.5f, true);
                index.setGravity(Gravity.CENTER);
                index.setBackground(Ui.round(0x14FFFFFF, 99, Ui.BORDER_SOFT, 0.8f, c));
                row.addView(index, new LinearLayout.LayoutParams(
                        Ui.dp(c, 30), Ui.dp(c, 30)));

                text = Ui.text(c, "", Ui.TEXT_2, 13.5f, false);
                text.setLineSpacing(Ui.dp(c, 4), 1f);
                LinearLayout.LayoutParams tLp = new LinearLayout.LayoutParams(
                        0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
                tLp.leftMargin = Ui.dp(c, 12);
                row.addView(text, tLp);

                row.setTag(new Object[]{index, text});
            } else {
                row = (LinearLayout) convertView;
                Object[] vs = (Object[]) row.getTag();
                index = (TextView) vs[0];
                text = (TextView) vs[1];
            }

            final Store.Memory m = data.get(position);
            index.setText(String.format(java.util.Locale.US, "%02d", position + 1));
            text.setText(m.content);

            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            lp.bottomMargin = Ui.dp(c, 9);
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
        Ui.dialog(getContext())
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
