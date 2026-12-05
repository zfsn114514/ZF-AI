package com.zfai.chat;

import android.app.AlertDialog;
import android.content.Context;
import android.content.DialogInterface;
import android.text.InputType;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.BaseAdapter;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ListView;
import android.widget.ScrollView;
import android.widget.TextView;

import java.util.ArrayList;
import java.util.List;

/** 角色页：多角色、人设、开场白，全部本地。 */
public class CharactersView extends LinearLayout {

    private final ChatView.Host host;
    private final ListView list;
    private final Adapter adapter = new Adapter();
    private final List<Store.Character> data = new ArrayList<>();

    public CharactersView(Context context, ChatView.Host host) {
        super(context);
        this.host = host;
        setOrientation(VERTICAL);
        setBackgroundColor(Ui.BG);

        LinearLayout header = Ui.row(context);
        header.setPadding(Ui.dp(context, 16), Ui.dp(context, 16),
                Ui.dp(context, 14), Ui.dp(context, 8));
        TextView title = Ui.text(context, "角色", Ui.TEXT, 21, true);
        header.addView(title, new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

        LinearLayout add = Ui.iconButton(context, R.drawable.ic_plus, Ui.ON_ACCENT,
                0, 38, 20);
        add.setBackground(Ui.gradCircle(Ui.GRAD_A, Ui.GRAD_B));
        add.setOnClickListener(new OnClickListener() {
            @Override
            public void onClick(View v) {
                editDialog(null);
            }
        });
        header.addView(add);
        addView(header, Ui.matchWrap());

        TextView tip = Ui.text(context, "点一下切过去聊 · 长按删除 · 编辑改人设", Ui.MUTED, 11, false);
        tip.setPadding(Ui.dp(context, 17), 0, Ui.dp(context, 17), Ui.dp(context, 8));
        addView(tip);

        list = new ListView(context);
        list.setBackgroundColor(Ui.BG);
        list.setDivider(null);
        list.setDividerHeight(0);
        list.setVerticalScrollBarEnabled(false);
        list.setPadding(Ui.dp(context, 14), 0, Ui.dp(context, 14), Ui.dp(context, 12));
        list.setClipToPadding(false);
        list.setAdapter(adapter);
        addView(list, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));
    }

    public void reload() {
        data.clear();
        data.addAll(ZfApp.store.characters());
        adapter.notifyDataSetChanged();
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
            TextView avatar;
            TextView name;
            TextView tag;
            TextView edit;
            if (convertView == null) {
                row = Ui.row(c);
                row.setPadding(Ui.dp(c, 12), Ui.dp(c, 12),
                        Ui.dp(c, 10), Ui.dp(c, 12));
                row.setBackground(Ui.round(Ui.SURFACE, 18, c));

                avatar = Ui.text(c, "Z", 0xFFF6F2FF, 17, true);
                avatar.setGravity(Gravity.CENTER);
                row.addView(avatar, new LinearLayout.LayoutParams(
                        Ui.dp(c, 46), Ui.dp(c, 46)));

                LinearLayout box = Ui.column(c);
                LinearLayout.LayoutParams boxLp = new LinearLayout.LayoutParams(
                        0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
                boxLp.leftMargin = Ui.dp(c, 13);
                row.addView(box, boxLp);

                name = Ui.text(c, "", Ui.TEXT, 15.5f, true);
                box.addView(name);
                tag = Ui.text(c, "", Ui.MUTED, 11.5f, false);
                tag.setMaxLines(1);
                tag.setEllipsize(android.text.TextUtils.TruncateAt.END);
                box.addView(tag, Ui.lp(ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT, 4, c));

                edit = Ui.text(c, "编辑", Ui.MUTED, 11, false);
                edit.setGravity(Gravity.CENTER);
                edit.setBackground(Ui.round(Ui.SURFACE2, 11, c));
                edit.setPadding(Ui.dp(c, 12), Ui.dp(c, 6),
                        Ui.dp(c, 12), Ui.dp(c, 6));
                edit.setClickable(true);
                row.addView(edit);

                row.setTag(new Object[]{avatar, name, tag, edit});
            } else {
                row = (LinearLayout) convertView;
                Object[] vs = (Object[]) row.getTag();
                avatar = (TextView) vs[0];
                name = (TextView) vs[1];
                tag = (TextView) vs[2];
                edit = (TextView) vs[3];
            }

            final Store.Character ch = data.get(position);
            boolean current = ch.id == host.currentCharacterId();
            avatar.setText(Ui.initial(ch.name));
            int tint = Ui.avatarColor(ch.name);
            avatar.setBackground(Ui.gradCircle(tint, Ui.mix(tint, 0xFFC4B5FD, 0.45f)));
            name.setText(ch.name);
            tag.setText(ch.tagline.isEmpty() ? "没有签名" : ch.tagline);

            if (current) {
                row.setBackground(Ui.round(0xFF1B2133, 18, Ui.ACCENT, 1.2f, c));
                name.setTextColor(Ui.ACCENT);
                edit.setText("当前");
                edit.setTextColor(Ui.ACCENT);
            } else {
                row.setBackground(Ui.round(Ui.SURFACE, 18, c));
                name.setTextColor(Ui.TEXT);
                edit.setText("编辑");
                edit.setTextColor(Ui.MUTED);
            }

            final int pos = position;
            row.setOnClickListener(new OnClickListener() {
                @Override
                public void onClick(View v) {
                    host.setCurrentCharacter(ch.id);
                    host.goChat();
                }
            });
            row.setOnLongClickListener(new OnLongClickListener() {
                @Override
                public boolean onLongClick(View v) {
                    deleteDialog(ch);
                    return true;
                }
            });
            edit.setOnClickListener(new OnClickListener() {
                @Override
                public void onClick(View v) {
                    editDialog(ch);
                }
            });

            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            lp.bottomMargin = Ui.dp(c, 8);
            row.setLayoutParams(lp);
            return row;
        }
    }

    // ------------------------------------------------------------------
    private EditText field(Context c, String hint, String value, boolean multiline) {
        EditText e = new EditText(c);
        e.setHint(hint);
        e.setHintTextColor(Ui.MUTED);
        e.setTextColor(Ui.TEXT);
        e.setTextSize(14);
        e.setBackground(Ui.round(Ui.SURFACE2, 10, c));
        e.setPadding(Ui.dp(c, 12), Ui.dp(c, 10), Ui.dp(c, 12), Ui.dp(c, 10));
        e.setText(value == null ? "" : value);
        if (multiline) {
            e.setMinLines(4);
            e.setGravity(Gravity.TOP | Gravity.START);
            e.setInputType(InputType.TYPE_CLASS_TEXT
                    | InputType.TYPE_TEXT_FLAG_MULTI_LINE);
        } else {
            e.setSingleLine(true);
            e.setInputType(InputType.TYPE_CLASS_TEXT);
        }
        return e;
    }

    private void editDialog(final Store.Character existing) {
        final Context c = getContext();
        boolean creating = existing == null;

        LinearLayout box = Ui.column(c);
        box.setPadding(Ui.dp(c, 18), Ui.dp(c, 10), Ui.dp(c, 18), Ui.dp(c, 4));

        TextView l1 = Ui.text(c, "名字", Ui.MUTED, 12, false);
        final EditText name = field(c, "比如 小白", creating ? "" : existing.name, false);
        TextView l2 = Ui.text(c, "一句话签名", Ui.MUTED, 12, false);
        final EditText tag = field(c, "显示在标题下的小字", creating ? "" : existing.tagline, false);
        TextView l3 = Ui.text(c, "人设（system prompt）", Ui.MUTED, 12, false);
        final EditText persona = field(c, "他是谁、怎么说话、有什么经历…",
                creating ? "" : existing.persona, true);
        TextView l4 = Ui.text(c, "开场白", Ui.MUTED, 12, false);
        final EditText greeting = field(c, "第一次打开对话时他说的话",
                creating ? "" : existing.greeting, false);

        box.addView(l1);
        box.addView(name, Ui.lp(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT, 4, c));
        box.addView(l2, Ui.lp(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT, 10, c));
        box.addView(tag, Ui.lp(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT, 4, c));
        box.addView(l3, Ui.lp(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT, 10, c));
        box.addView(persona, Ui.lp(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT, 4, c));
        box.addView(l4, Ui.lp(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT, 10, c));
        box.addView(greeting, Ui.lp(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT, 4, c));

        ScrollView scroll = new ScrollView(c);
        scroll.setFillViewport(true);
        scroll.addView(box);

        AlertDialog.Builder b = new AlertDialog.Builder(c);
        b.setTitle(creating ? "新建角色" : "编辑角色");
        b.setView(scroll);
        b.setNegativeButton("取消", null);
        if (existing != null) {
            b.setNeutralButton("删除", new DialogInterface.OnClickListener() {
                @Override
                public void onClick(DialogInterface d, int w) {
                    deleteDialog(existing);
                }
            });
        }
        b.setPositiveButton("保存", new DialogInterface.OnClickListener() {
            @Override
            public void onClick(DialogInterface d, int w) {
                String n = name.getText().toString().trim();
                if (n.isEmpty()) {
                    host.toast("名字不能为空");
                    return;
                }
                Store.Character ch = existing == null ? new Store.Character() : existing;
                ch.name = n;
                ch.tagline = tag.getText().toString().trim();
                ch.persona = persona.getText().toString();
                ch.greeting = greeting.getText().toString().trim();
                if (existing == null) {
                    long id = ZfApp.store.insertCharacter(ch);
                    host.setCurrentCharacter(id);
                } else {
                    ZfApp.store.updateCharacter(ch);
                }
                host.onCharactersChanged();
                reload();
            }
        });
        b.show();
    }

    private void deleteDialog(final Store.Character ch) {
        host.confirm("删除角色", "「" + ch.name + "」和它的聊天记录、记忆都会删掉。",
                new Runnable() {
                    @Override
                    public void run() {
                        ZfApp.store.deleteCharacter(ch.id);
                        List<Store.Character> left = ZfApp.store.characters();
                        if (left.isEmpty()) {
                            Store.Character fresh = new Store.Character();
                            fresh.name = "ZF";
                            fresh.tagline = "你的随身 AI";
                            fresh.persona = "你是 ZF，一个住在手机里的 AI 伙伴，说话自然、简短。";
                            fresh.greeting = "我在。";
                            long id = ZfApp.store.insertCharacter(fresh);
                            host.setCurrentCharacter(id);
                        } else if (ch.id == host.currentCharacterId()) {
                            host.setCurrentCharacter(left.get(0).id);
                        }
                        host.onCharactersChanged();
                        reload();
                    }
                });
    }
}
