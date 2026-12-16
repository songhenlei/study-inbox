package org.studyinbox.mobile;

import android.app.AlertDialog;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.text.InputType;
import android.webkit.ValueCallback;
import android.widget.EditText;
import android.widget.LinearLayout;

import java.net.URI;

public final class MainActivity extends BrowserActivity {
    private static final int PICK_PDF = 41;
    private volatile URI home;
    private ValueCallback<Uri[]> fileResult;
    private boolean clearHistory;

    @Override protected void onCreate(Bundle state) {
        String saved = Sites.home(getPreferences(MODE_PRIVATE).getString("home", Sites.DEFAULT));
        home = URI.create(saved == null ? Sites.DEFAULT : saved);
        super.onCreate(state);
    }

    @Override String title() { return "学习收件箱"; }
    @Override String startPage() { return home.toString(); }
    @Override String errorHint() {
        return "127.0.0.1 指这部手机。请在电脑运行 start.cmd lan，连接同一可信网络，再点「地址」填入电脑显示的网址。\n\n也可以点「易班」直接从手机读取课群。";
    }

    @Override void actions(LinearLayout bar) {
        action(bar, "易班", v -> startActivity(new Intent(this, YibanActivity.class)));
        action(bar, "刷新", v -> refresh());
        action(bar, "地址", v -> address());
    }

    @Override boolean allowed(URI url) { return Sites.sameOrigin(home, url); }

    @Override void pageChanged(URI url, boolean ready) {
        if (!ready) returnFile(null);
        if (ready && clearHistory) {
            web.clearHistory();
            clearHistory = false;
        }
    }

    private void address() {
        EditText input = new EditText(this);
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        input.setSingleLine();
        input.setText(startPage());
        input.setSelectAllOnFocus(true);
        input.setTextSize(15);
        LinearLayout field = new LinearLayout(this);
        field.setPadding(dp(22), dp(12), dp(22), 0);
        field.addView(input, -1, -2);
        AlertDialog dialog = new AlertDialog.Builder(this)
                .setTitle("电脑服务地址")
                .setMessage("仅连接自己的电脑。HTTP 不加密，限可信网络。\n示例 http://192.168.1.8:8789/web/")
                .setView(field)
                .setNegativeButton("取消", null).setNeutralButton("默认", null)
                .setPositiveButton("连接", null).show();
        dialog.getButton(AlertDialog.BUTTON_NEUTRAL).setOnClickListener(v -> input.setText(Sites.DEFAULT));
        dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v -> {
            String value = Sites.home(input.getText().toString());
            if (value == null) {
                input.setError("请填写局域网或 Tailscale 地址，路径为 /web/");
                return;
            }
            web.stopLoading();
            home = URI.create(value);
            getPreferences(MODE_PRIVATE).edit().putString("home", value).apply();
            clearHistory = true;
            dialog.dismiss();
            open(value);
        });
    }

    @Override void externalLink(URI url) {
        if (url == null || !"https".equals(url.getScheme())) {
            toast("只能打开 HTTPS 站外链接");
            return;
        }
        new AlertDialog.Builder(this).setTitle("在外部应用中打开？")
                .setMessage(url.getHost()).setNegativeButton("取消", null)
                .setPositiveButton("打开", (d, i) -> {
                    try {
                        startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url.toASCIIString()))
                                .addCategory(Intent.CATEGORY_BROWSABLE));
                    } catch (ActivityNotFoundException e) {
                        toast("未找到浏览器");
                    }
                }).show();
    }

    @Override boolean pickFile(ValueCallback<Uri[]> callback) {
        if (fileResult != null) return false;
        fileResult = callback;
        try {
            Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT)
                    .addCategory(Intent.CATEGORY_OPENABLE).setType("application/pdf");
            startActivityForResult(intent, PICK_PDF);
        } catch (ActivityNotFoundException e) {
            returnFile(null);
            toast("未找到文件选择器");
        }
        return true;
    }

    @Override protected void onActivityResult(int code, int result, Intent data) {
        super.onActivityResult(code, result, data);
        if (code != PICK_PDF || fileResult == null) return;
        Uri uri = result == RESULT_OK && data != null ? data.getData() : null;
        boolean ok = uri != null && "content".equals(uri.getScheme()) && uri.getAuthority() != null
                && allowed(Sites.parse(web.getUrl()));
        try {
            ok = ok && "application/pdf".equals(getContentResolver().getType(uri));
        } catch (SecurityException e) {
            ok = false;
        }
        returnFile(ok ? new Uri[]{uri} : null);
        if (!ok && uri != null) toast("请选择可读取的 PDF 文件");
    }

    private void returnFile(Uri[] result) {
        ValueCallback<Uri[]> callback = fileResult;
        fileResult = null;
        if (callback != null) callback.onReceiveValue(result);
    }

    @Override protected void onDestroy() {
        returnFile(null);
        super.onDestroy();
    }
}
