#define main ai_mirror_input_main
#include "ai_mirror_input.c"
#undef main
#include <assert.h>

/* These stand in for libwayland's, so handle_line runs without a compositor. xkbcommon is the real one. */
static int sent;
struct wl_proxy *wl_proxy_marshal_flags(struct wl_proxy *proxy, uint32_t opcode,
		const struct wl_interface *interface, uint32_t version, uint32_t flags, ...) {
	(void)proxy; (void)interface; (void)version; (void)flags;
	sent += opcode == ZWP_VIRTUAL_KEYBOARD_V1_KEY;
	return NULL;
}
uint32_t wl_proxy_get_version(struct wl_proxy *proxy) { (void)proxy; return 1; }
int wl_display_roundtrip(struct wl_display *d) { (void)d; return 0; }
int wl_display_flush(struct wl_display *d) { (void)d; return 0; }

static bool ctrl_after(const char *lines) {
	char copy[128];
	snprintf(copy, sizeof(copy), "%s", lines);
	for (char *line = strtok(copy, "\n"); line; line = strtok(NULL, "\n")) {
		handle_line(line);
	}
	return xkb_state_mod_name_is_active(key_state, XKB_MOD_NAME_CTRL, XKB_STATE_MODS_DEPRESSED) == 1;
}

/* The gate holds keys as a set: one release must end a Ctrl that was pressed twice (#182). */
static void test_keys(void) {
	xkb_ctx = xkb_context_new(XKB_CONTEXT_NO_FLAGS);
	struct xkb_rule_names names = { .rules = "evdev", .model = "pc105", .layout = "us" };
	default_map = xkb_keymap_new_from_names(xkb_ctx, &names, XKB_KEYMAP_COMPILE_NO_FLAGS);
	key_state = xkb_state_new(default_map);
	assert(key_state);
	assert(ctrl_after("K 29 1"));
	assert(!ctrl_after("K 29 0"));
	assert(!ctrl_after("K 29 1\nK 29 1\nK 29 0"));
	assert(!ctrl_after("K 29 1\nP 29"));
	assert(!ctrl_after("K 29 1\nP 29 17"));
	assert(!ctrl_after("P 29 29"));
	assert(!ctrl_after("K 29 1\nK 29 1\nC"));
	sent = 0;
	assert(!ctrl_after("P 29 17"));
	assert(sent == 4);
}

/* A button pressed again takes no second place, so every button that is down is released (#182). */
static void test_buttons(void) {
	for (int i = 0; i < 20; i++) {
		ctrl_after("B 272 1");
	}
	ctrl_after("B 273 1");
	assert(n_btns_down == 2 && btns_down[0] == 272 && btns_down[1] == 273);
	ctrl_after("B 272 0");
	assert(n_btns_down == 1 && btns_down[0] == 273);
	ctrl_after("C");
	assert(n_btns_down == 0);
}

int main(void) {
	test_keys();
	test_buttons();
	assert(parse_extent("100", &extent_w));
	assert(parse_extent("200", &extent_h));
	uint32_t ignored, x, y;
	assert(!parse_extent("0", &ignored));
	assert(!parse_extent("-1", &ignored));
	assert(!parse_extent("2147483648", &ignored));
	assert(parse_move(" 0 0", &x, &y) && x == 0 && y == 0);
	assert(parse_move(" 99 199", &x, &y) && x == 99 && y == 199);
	assert(!parse_move(" -1 0", &x, &y));
	assert(!parse_move(" 0 200", &x, &y));
	assert(!parse_move(" 100 199", &x, &y));
	assert(!parse_move(" 4294967296 1", &x, &y));
	assert(!parse_move(" 1 2 extra", &x, &y));
	return 0;
}
