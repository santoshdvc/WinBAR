package com.winbar.app;

import android.content.Context;
import android.content.res.ColorStateList;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.RectF;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.StateListDrawable;
import android.os.Build;
import android.text.InputFilter;
import android.text.InputType;
import android.util.StateSet;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.ViewParent;
import android.view.ViewTreeObserver;
import android.view.WindowInsets;
import android.view.WindowManager;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputMethodManager;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.HorizontalScrollView;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;

import java.util.List;

/**
 * Pairing screen and in-session controls. Built entirely in code so the APK has
 * no XML layout inflation or AndroidX dependency.
 */
final class SetupOverlay extends FrameLayout {
    interface Actions {
        void onConnect();

        void onUsb();

        void onScan();

        void onDisconnect();

        void onHide();

        void onHostPicked(DiscoveryClient.Host host);
    }

    private final Actions actions;
    private final ScrollView scroll;
    private final LinearLayout outer;
    private final LinearLayout card;
    private final ViewTreeObserver.OnGlobalLayoutListener layoutListener = this::revealFocusedField;
    private final LinearLayout headerRow;
    private final LinearLayout statusRow;
    private final FrameLayout spinnerBox;
    private final ProgressBar spinner;
    private final TextView statusText;
    private final TextView scanBtn;
    private final LinearLayout formGroup;
    private final LinearLayout fieldsRow;
    private final LinearLayout foundRow;
    private final LinearLayout foundChips;
    private final LinearLayout connectedGroup;
    private final TextView connectedTitle;
    private final TextView connectedSub;
    private final TextView connectedDetail;
    private final TextView footnote;
    private final EditText hostInput;
    private final EditText portInput;
    private final EditText pinInput;
    private final Button usbBtn;
    private final Button connectBtn;
    private final Button hideBtn;
    private final Button disconnectBtn;
    private String foundSignature = "";
    private boolean connectedMode = false;

    SetupOverlay(Context context, Actions actions) {
        super(context);
        this.actions = actions;
        setBackgroundColor(0xE0070C18);
        setClickable(true);
        setFocusable(true);

        scroll = new ScrollView(context);
        scroll.setFillViewport(true);
        scroll.setVerticalScrollBarEnabled(false);
        scroll.setClipToPadding(false);
        addView(scroll, new LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT));

        outer = new LinearLayout(context);
        outer.setOrientation(LinearLayout.VERTICAL);
        outer.setGravity(Gravity.CENTER);
        outer.setPadding(dp(12), dp(10), dp(12), dp(10));
        scroll.addView(outer, new ScrollView.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        card = new LinearLayout(context);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setBackground(Ui.rounded(Ui.CARD, Ui.LINE, dp(1), dp(20)));
        card.setPadding(dp(22), dp(16), dp(22), dp(16));
        card.setElevation(dp(16));
        outer.addView(card, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        // ------------------------------------------------------------- header
        headerRow = new LinearLayout(context);
        headerRow.setOrientation(LinearLayout.HORIZONTAL);
        headerRow.setGravity(Gravity.CENTER_VERTICAL);
        MarkView mark = new MarkView(context, dp(36));
        LinearLayout.LayoutParams markLp = new LinearLayout.LayoutParams(dp(36), dp(36));
        markLp.rightMargin = dp(10);
        headerRow.addView(mark, markLp);

        LinearLayout titleBox = new LinearLayout(context);
        titleBox.setOrientation(LinearLayout.VERTICAL);
        TextView appTitle = text("WinBAR", 20, Ui.TEXT, Ui.bold());
        appTitle.setIncludeFontPadding(false);
        titleBox.addView(appTitle);
        TextView appTag = text("ANDROID STRIP DISPLAY", 9, Ui.FAINT, Ui.medium());
        appTag.setLetterSpacing(0.16f);
        appTag.setIncludeFontPadding(false);
        LinearLayout.LayoutParams tagLp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        tagLp.topMargin = dp(3);
        titleBox.addView(appTag, tagLp);
        headerRow.addView(titleBox, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

        TextView version = text("v" + MainActivity.APP_VERSION, 10, Ui.FAINT, Ui.regular());
        headerRow.addView(version);
        card.addView(headerRow, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        // ------------------------------------------------------------- status row
        statusRow = new LinearLayout(context);
        statusRow.setOrientation(LinearLayout.HORIZONTAL);
        statusRow.setGravity(Gravity.CENTER_VERTICAL);
        LinearLayout.LayoutParams statusLp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        statusLp.topMargin = dp(8);

        spinnerBox = new FrameLayout(context);
        spinner = new ProgressBar(context, null, android.R.attr.progressBarStyleSmall);
        spinner.setIndeterminate(true);
        spinner.setIndeterminateTintList(ColorStateList.valueOf(Ui.MINT));
        spinnerBox.addView(spinner, new FrameLayout.LayoutParams(dp(16), dp(16), Gravity.CENTER));
        spinner.setVisibility(View.INVISIBLE);
        LinearLayout.LayoutParams spinnerLp = new LinearLayout.LayoutParams(dp(22), dp(22));
        statusRow.addView(spinnerBox, spinnerLp);

        statusText = text("Scanning Wi-Fi for your PC…", 12, Ui.MUTED, Ui.regular());
        statusText.setLineSpacing(0f, 1.08f);
        statusRow.addView(statusText, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

        scanBtn = text("SCAN WI-FI", 10, Ui.MINT, Ui.bold());
        scanBtn.setLetterSpacing(0.06f);
        scanBtn.setPadding(dp(10), dp(5), dp(10), dp(5));
        scanBtn.setBackground(Ui.rippleRounded(context, 0x00000000, 0x00000000, 0f, 16f, 0x33FFFFFF));
        scanBtn.setOnClickListener(v -> actions.onScan());
        statusRow.addView(scanBtn, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        card.addView(statusRow, statusLp);

        // ---------------------------------------------------------------- form
        formGroup = new LinearLayout(context);
        formGroup.setOrientation(LinearLayout.VERTICAL);
        card.addView(formGroup, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        fieldsRow = new LinearLayout(context);
        fieldsRow.setOrientation(LinearLayout.HORIZONTAL);
        fieldsRow.setGravity(Gravity.BOTTOM);
        LinearLayout.LayoutParams fieldsLp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        fieldsLp.topMargin = dp(4);
        formGroup.addView(fieldsRow, fieldsLp);

        hostInput = makeInput("192.168.1.24", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI, 40, EditorInfo.IME_ACTION_NEXT);
        portInput = makeInput("8765", InputType.TYPE_CLASS_NUMBER, 5, EditorInfo.IME_ACTION_NEXT);
        pinInput = makeInput("4 digits", InputType.TYPE_CLASS_NUMBER, 4, EditorInfo.IME_ACTION_DONE);
        addField(fieldsRow, "PC ADDRESS", hostInput, 1f);
        addField(fieldsRow, "PORT", portInput, 0f);
        addField(fieldsRow, "PAIR CODE", pinInput, 0f);
        hostInput.setNextFocusForwardId(portInput.getId());
        portInput.setNextFocusForwardId(pinInput.getId());
        pinInput.setOnEditorActionListener((v, actionId, event) -> {
            boolean enter = event != null && event.getKeyCode() == KeyEvent.KEYCODE_ENTER && event.getAction() == KeyEvent.ACTION_DOWN;
            if (actionId == EditorInfo.IME_ACTION_DONE || enter) {
                actions.onConnect();
                return true;
            }
            return false;
        });
        hostInput.setOnEditorActionListener((v, actionId, event) -> {
            if (actionId == EditorInfo.IME_ACTION_NEXT) {
                portInput.requestFocus();
                return true;
            }
            if (actionId == EditorInfo.IME_ACTION_DONE) {
                actions.onConnect();
                return true;
            }
            return false;
        });
        portInput.setOnEditorActionListener((v, actionId, event) -> {
            if (actionId == EditorInfo.IME_ACTION_NEXT || actionId == EditorInfo.IME_ACTION_DONE) {
                pinInput.requestFocus();
                return true;
            }
            return false;
        });

        // buttons
        LinearLayout buttonRow = new LinearLayout(context);
        buttonRow.setOrientation(LinearLayout.HORIZONTAL);
        buttonRow.setGravity(Gravity.CENTER_VERTICAL);
        LinearLayout.LayoutParams buttonLp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        buttonLp.topMargin = dp(10);
        formGroup.addView(buttonRow, buttonLp);

        usbBtn = makeButton("USB MODE", false);
        usbBtn.setOnClickListener(v -> actions.onUsb());
        LinearLayout.LayoutParams usbLp = new LinearLayout.LayoutParams(dp(122), dp(44));
        usbLp.rightMargin = dp(10);
        buttonRow.addView(usbBtn, usbLp);

        connectBtn = makeButton("CONNECT", true);
        connectBtn.setOnClickListener(v -> actions.onConnect());
        buttonRow.addView(connectBtn, new LinearLayout.LayoutParams(0, dp(44), 1f));

        // discovered hosts
        foundRow = new LinearLayout(context);
        foundRow.setOrientation(LinearLayout.HORIZONTAL);
        foundRow.setGravity(Gravity.CENTER_VERTICAL);
        LinearLayout.LayoutParams foundLp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        foundLp.topMargin = dp(8);
        formGroup.addView(foundRow, foundLp);
        foundRow.setVisibility(View.GONE);

        TextView foundLabel = text("FOUND", 9, Ui.FAINT, Ui.medium());
        foundLabel.setLetterSpacing(0.14f);
        LinearLayout.LayoutParams foundLabelLp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        foundLabelLp.rightMargin = dp(8);
        foundRow.addView(foundLabel, foundLabelLp);

        HorizontalScrollView chipScroll = new HorizontalScrollView(context);
        chipScroll.setHorizontalScrollBarEnabled(false);
        chipScroll.setOverScrollMode(View.OVER_SCROLL_NEVER);
        foundChips = new LinearLayout(context);
        foundChips.setOrientation(LinearLayout.HORIZONTAL);
        foundChips.setGravity(Gravity.CENTER_VERTICAL);
        chipScroll.addView(foundChips, new HorizontalScrollView.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        foundRow.addView(chipScroll, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

        footnote = text("Wi-Fi: connect the phone to the same network as the PC. USB: press Link over USB in the PC app, then tap USB MODE here. The 4-digit pairing code is shown in the PC app.", 11, Ui.FAINT, Ui.regular());
        footnote.setLineSpacing(dp(1.5f), 1.08f);
        LinearLayout.LayoutParams footLp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        footLp.topMargin = dp(7);
        formGroup.addView(footnote, footLp);

        // ------------------------------------------------------- connected view
        connectedGroup = new LinearLayout(context);
        connectedGroup.setOrientation(LinearLayout.VERTICAL);
        connectedGroup.setVisibility(View.GONE);
        card.addView(connectedGroup, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        TextView liveTag = text("●  LIVE CONNECTION", 10, Ui.MINT, Ui.bold());
        liveTag.setLetterSpacing(0.1f);
        LinearLayout.LayoutParams liveLp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        liveLp.topMargin = dp(14);
        connectedGroup.addView(liveTag, liveLp);

        connectedTitle = text("Connected", 22, Ui.TEXT, Ui.bold());
        LinearLayout.LayoutParams ctLp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        ctLp.topMargin = dp(5);
        connectedGroup.addView(connectedTitle, ctLp);

        connectedSub = text("Streaming live from your PC", 13, Ui.MINT, Ui.medium());
        LinearLayout.LayoutParams csLp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        csLp.topMargin = dp(3);
        connectedGroup.addView(connectedSub, csLp);

        connectedDetail = text("", 11, Ui.MUTED, Ui.regular());
        connectedDetail.setLineSpacing(dp(1.5f), 1.08f);
        LinearLayout.LayoutParams cdLp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        cdLp.topMargin = dp(6);
        connectedGroup.addView(connectedDetail, cdLp);

        LinearLayout connectedButtons = new LinearLayout(context);
        connectedButtons.setOrientation(LinearLayout.HORIZONTAL);
        connectedButtons.setGravity(Gravity.CENTER_VERTICAL);
        LinearLayout.LayoutParams cbLp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        cbLp.topMargin = dp(14);
        connectedGroup.addView(connectedButtons, cbLp);

        hideBtn = makeButton("HIDE CONTROLS", true);
        hideBtn.setOnClickListener(v -> actions.onHide());
        connectedButtons.addView(hideBtn, new LinearLayout.LayoutParams(0, dp(44), 1f));

        disconnectBtn = makeButton("DISCONNECT", false);
        disconnectBtn.setOnClickListener(v -> actions.onDisconnect());
        LinearLayout.LayoutParams discLp = new LinearLayout.LayoutParams(dp(132), dp(44));
        discLp.leftMargin = dp(10);
        connectedButtons.addView(disconnectBtn, discLp);

        TextView hint = text("Tap the phone screen anytime to reopen these controls. If touch passthrough is on, use a two-finger tap or the Back button.", 11, Ui.FAINT, Ui.regular());
        hint.setLineSpacing(dp(1.5f), 1.08f);
        LinearLayout.LayoutParams hintLp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        hintLp.topMargin = dp(10);
        connectedGroup.addView(hint, hintLp);

        getViewTreeObserver().addOnGlobalLayoutListener(layoutListener);

        // Android 15+ draws apps edge-to-edge, so the soft keyboard overlays the
        // window instead of resizing it. Lift the scrolling content above the
        // keyboard ourselves using the IME inset.
        setOnApplyWindowInsetsListener((v, insets) -> {
            int imeBottom;
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                imeBottom = insets.getInsets(WindowInsets.Type.ime()).bottom;
            } else {
                imeBottom = insets.getSystemWindowInsetBottom();
            }
            if (v.getPaddingBottom() != imeBottom) {
                v.setPadding(0, 0, 0, imeBottom);
            }
            return insets;
        });
        requestApplyInsets();
    }

    @Override
    protected void onDetachedFromWindow() {
        ViewTreeObserver observer = getViewTreeObserver();
        if (observer.isAlive()) {
            observer.removeOnGlobalLayoutListener(layoutListener);
        }
        super.onDetachedFromWindow();
    }

    /**
     * In landscape the soft keyboard can cover most of the screen. Whenever the
     * layout changes (for example the IME opens), scroll the form so the focused
     * field stays visible above the keyboard.
     */
    private void revealFocusedField() {
        View focused = findFocus();
        if (!(focused instanceof EditText) || formGroup.getVisibility() != View.VISIBLE) {
            return;
        }
        // Scroll so the whole row of fields (labels and inputs) sits at the top.
        int top = 0;
        View node = fieldsRow;
        while (node != null && node != outer) {
            top += node.getTop();
            ViewParent parent = node.getParent();
            node = parent instanceof View ? (View) parent : null;
        }
        if (node != outer) {
            return;
        }
        final int fieldTop = top;
        scroll.post(() -> {
            View content = scroll.getChildAt(0);
            if (content == null) {
                return;
            }
            int maxScroll = Math.max(0, content.getHeight() - scroll.getHeight());
            int target = Math.min(Math.max(0, fieldTop - dp(10)), maxScroll);
            if (target > 0 && Math.abs(scroll.getScrollY() - target) > dp(4)) {
                scroll.smoothScrollTo(0, target);
            }
        });
    }

    @Override
    protected void onMeasure(int widthMeasureSpec, int heightMeasureSpec) {
        // Keep the card a comfortable reading width on wide phone screens.
        int available = MeasureSpec.getSize(widthMeasureSpec);
        int desired = Math.min(Math.max(dp(300), available - dp(24)), dp(620));
        ViewGroup.LayoutParams lp = card.getLayoutParams();
        if (lp != null && lp.width != desired) {
            lp.width = desired;
        }
        super.onMeasure(widthMeasureSpec, heightMeasureSpec);
    }

    // ------------------------------------------------------------- field setup
    private void addField(LinearLayout row, String label, EditText input, float weight) {
        LinearLayout box = new LinearLayout(getContext());
        box.setOrientation(LinearLayout.VERTICAL);
        TextView caption = text(label, 9, Ui.FAINT, Ui.medium());
        caption.setLetterSpacing(0.12f);
        LinearLayout.LayoutParams capLp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        capLp.leftMargin = dp(2);
        capLp.bottomMargin = dp(4);
        box.addView(caption, capLp);
        box.addView(input, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(44)));
        LinearLayout.LayoutParams lp;
        if (weight > 0f) {
            lp = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, weight);
        } else if (input == portInput) {
            lp = new LinearLayout.LayoutParams(dp(74), ViewGroup.LayoutParams.WRAP_CONTENT);
        } else {
            lp = new LinearLayout.LayoutParams(dp(104), ViewGroup.LayoutParams.WRAP_CONTENT);
        }
        lp.leftMargin = dp(8);
        row.addView(box, lp);
    }

    private Drawable inputBackground() {
        StateListDrawable states = new StateListDrawable();
        GradientDrawable focused = Ui.rounded(Ui.INPUT, Ui.MINT, dp(1.4f), dp(10));
        GradientDrawable normal = Ui.rounded(Ui.INPUT, 0xFF2A3B5C, dp(1f), dp(10));
        states.addState(new int[]{android.R.attr.state_focused}, focused);
        states.addState(StateSet.WILD_CARD, normal);
        return states;
    }

    private EditText makeInput(String hint, int inputType, int maxLength, int imeAction) {
        EditText input = new EditText(getContext());
        input.setHint(hint);
        input.setHintTextColor(0xFF52617C);
        input.setTextColor(Ui.TEXT);
        input.setTextSize(14.5f);
        input.setTypeface(Ui.medium());
        input.setInputType(inputType);
        input.setFilters(new InputFilter[]{new InputFilter.LengthFilter(maxLength)});
        input.setSingleLine(true);
        input.setSelectAllOnFocus(true);
        // Keep the compact keyboard in landscape instead of the fullscreen
        // "extract" editor that hides the pairing form.
        input.setImeOptions(imeAction | EditorInfo.IME_FLAG_NO_EXTRACT_UI);
        input.setBackground(inputBackground());
        input.setPadding(dp(11), 0, dp(11), 0);
        input.setIncludeFontPadding(false);
        input.setGravity(Gravity.CENTER_VERTICAL);
        input.setCursorVisible(true);
        return input;
    }

    private Button makeButton(String label, boolean primary) {
        Button button = new Button(getContext());
        button.setText(label);
        button.setAllCaps(false);
        button.setTextSize(13.5f);
        button.setTypeface(Ui.bold());
        button.setLetterSpacing(0.04f);
        button.setTextColor(primary ? Ui.MINT_TEXT : Ui.TEXT);
        if (primary) {
            button.setBackground(Ui.rippleRounded(getContext(), Ui.MINT, Ui.MINT, 0f, 12f, 0x33000000));
        } else {
            button.setBackground(Ui.rippleRounded(getContext(), 0xFF17243B, 0xFF2F4266, 1f, 12f, 0x33FFFFFF));
        }
        button.setMinHeight(0);
        button.setMinWidth(0);
        button.setMinimumHeight(0);
        button.setMinimumWidth(0);
        button.setPadding(dp(8), 0, dp(8), 0);
        button.setGravity(Gravity.CENTER);
        button.setIncludeFontPadding(false);
        button.setStateListAnimator(null);
        return button;
    }

    private TextView text(String value, float sizeSp, int color, android.graphics.Typeface typeface) {
        TextView view = new TextView(getContext());
        view.setText(value);
        view.setTextSize(sizeSp);
        view.setTextColor(color);
        view.setTypeface(typeface);
        view.setIncludeFontPadding(false);
        return view;
    }

    private int dp(float value) {
        return Ui.dp(getContext(), value);
    }

    // ------------------------------------------------------------- public API
    String getHost() {
        return hostInput.getText() == null ? "" : hostInput.getText().toString().trim();
    }

    String getPort() {
        return portInput.getText() == null ? "" : portInput.getText().toString().trim();
    }

    String getPin() {
        return pinInput.getText() == null ? "" : pinInput.getText().toString().trim();
    }

    void setHost(String host) {
        hostInput.setText(host == null ? "" : host);
        hostInput.setSelection(hostInput.getText().length());
    }

    void setPort(int port) {
        portInput.setText(String.valueOf(port));
    }

    void setPin(String pin) {
        pinInput.setText(pin == null ? "" : pin);
    }

    void applyHost(String host, int port) {
        setHost(host);
        setPort(port);
    }

    void focusPin() {
        pinInput.postDelayed(() -> {
            pinInput.requestFocus();
            InputMethodManager imm = (InputMethodManager) getContext().getSystemService(Context.INPUT_METHOD_SERVICE);
            if (imm != null) {
                imm.showSoftInput(pinInput, InputMethodManager.SHOW_IMPLICIT);
            }
        }, 80);
    }

    void hideKeyboard() {
        hostInput.clearFocus();
        portInput.clearFocus();
        pinInput.clearFocus();
        InputMethodManager imm = (InputMethodManager) getContext().getSystemService(Context.INPUT_METHOD_SERVICE);
        if (imm != null && getWindowToken() != null) {
            imm.hideSoftInputFromWindow(getWindowToken(), 0);
        }
    }

    boolean isConnectedMode() {
        return connectedMode;
    }

    void setStatus(String message, boolean busy, boolean error) {
        statusText.setText(message == null ? "" : message);
        if (error) {
            statusText.setTextColor(Ui.CORAL);
        } else if (busy) {
            statusText.setTextColor(0xFFDCE6F7);
        } else {
            statusText.setTextColor(Ui.MUTED);
        }
        spinner.setVisibility(busy ? View.VISIBLE : View.INVISIBLE);
    }

    void setConnecting(boolean connecting) {
        connectBtn.setEnabled(!connecting);
        connectBtn.setAlpha(connecting ? 0.72f : 1f);
        connectBtn.setText(connecting ? "Connecting…" : "CONNECT");
    }

    void setConnected(boolean connected, String title, String subtitle, String detail) {
        connectedMode = connected;
        if (connected) {
            hideKeyboard();
            formGroup.setVisibility(View.GONE);
            foundRow.setVisibility(View.GONE);
            statusRow.setVisibility(View.GONE);
            connectedGroup.setVisibility(View.VISIBLE);
            connectedTitle.setText(title);
            connectedSub.setText(subtitle);
            connectedDetail.setText(detail);
            connectBtn.setEnabled(true);
            connectBtn.setAlpha(1f);
            connectBtn.setText("CONNECT");
            spinner.setVisibility(View.INVISIBLE);
        } else {
            connectedGroup.setVisibility(View.GONE);
            statusRow.setVisibility(View.VISIBLE);
            formGroup.setVisibility(View.VISIBLE);
            scanBtn.setVisibility(View.VISIBLE);
            scroll.scrollTo(0, 0);
            connectBtn.setEnabled(true);
            connectBtn.setAlpha(1f);
            connectBtn.setText("CONNECT");
        }
    }

    void setFoundHosts(List<DiscoveryClient.Host> hosts) {
        StringBuilder signature = new StringBuilder();
        if (hosts != null) {
            for (DiscoveryClient.Host host : hosts) {
                signature.append(host.key()).append('|').append(host.name).append(';');
            }
        }
        String sig = signature.toString();
        if (sig.equals(foundSignature)) {
            return;
        }
        foundSignature = sig;
        if (hosts == null || hosts.isEmpty()) {
            foundRow.setVisibility(View.GONE);
            return;
        }
        foundChips.removeAllViews();
        int shown = 0;
        for (DiscoveryClient.Host host : hosts) {
            if (shown++ >= 5) {
                break;
            }
            TextView chip = new TextView(getContext());
            chip.setText(host.label());
            chip.setTextSize(11f);
            chip.setTypeface(Ui.medium());
            chip.setTextColor(Ui.MINT);
            chip.setSingleLine(true);
            chip.setIncludeFontPadding(false);
            chip.setPadding(dp(11), dp(6), dp(11), dp(6));
            chip.setBackground(Ui.rippleRounded(getContext(), 0xFF102A2B, 0xFF2B6A66, 1f, 18f, 0x335EEAD4));
            chip.setOnClickListener(v -> {
                applyHost(host.host, host.port);
                actions.onHostPicked(host);
            });
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            lp.rightMargin = dp(6);
            foundChips.addView(chip, lp);
        }
        if (!connectedMode) {
            foundRow.setVisibility(View.VISIBLE);
        }
    }

    /** Small vector-like logo mark drawn on a Canvas. */
    private static final class MarkView extends View {
        private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final RectF rect = new RectF();

        MarkView(Context context, int size) {
            super(context);
            setLayoutParams(new LinearLayout.LayoutParams(size, size));
        }

        @Override
        protected void onDraw(Canvas canvas) {
            float w = Math.min(getWidth(), getHeight());
            BrandMark.draw(canvas, (getWidth() - w) / 2f, (getHeight() - w) / 2f, w, paint, rect);
        }
    }
}
