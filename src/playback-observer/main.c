/* Emit PipeWire registry events in order, with barriers on the same connection. */
#include <errno.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <pipewire/pipewire.h>
#include <pipewire/extensions/metadata.h>

#define OBJECT_LIMIT 4096

static const char *default_key = "default.audio.sink";

struct observer {
	struct pw_main_loop *loop;
	struct pw_registry *registry;
	struct pw_core *core;
	struct spa_list objects;
	unsigned count;
	int barrier;
};

struct watch {
	struct spa_list item;
	struct pw_proxy *proxy;
	struct spa_hook events;
	uint32_t id;
	uint64_t serial;
	char kind;
};

static void fail(void) {
	puts("E");
	exit(1);
}

static const char *get(const struct spa_dict *props, const char *key) {
	return props ? spa_dict_lookup(props, key) : NULL;
}

/* Only decimal numbers and hex-encoded property bytes go on stdout. */
static void field(const char *value) {
	if (!value || !*value) {
		fputs(" -", stdout);
		return;
	}
	if (strlen(value) > 1024)
		fail();
	putchar(' ');
	for (const unsigned char *s = (const unsigned char *)value; *s; ++s)
		printf("%02x", *s);
}

static void node(void *data, const struct pw_node_info *info) {
	struct watch *w = data;
	if (!(info->change_mask & PW_NODE_CHANGE_MASK_PROPS))
		return;
	printf("N %u %" PRIu64, w->id, w->serial);
	field(get(info->props, PW_KEY_NODE_NAME));
	field(get(info->props, PW_KEY_MEDIA_CLASS));
	field(get(info->props, PW_KEY_CLIENT_ID));
	putchar('\n');
}

static void port(void *data, const struct pw_port_info *info) {
	struct watch *w = data;
	if (!(info->change_mask & PW_PORT_CHANGE_MASK_PROPS))
		return;
	printf("P %u %" PRIu64, w->id, w->serial);
	field(get(info->props, PW_KEY_NODE_ID));
	field(get(info->props, PW_KEY_PORT_MONITOR));
	printf(" %c\n", info->direction == PW_DIRECTION_OUTPUT ? 'o' : 'i');
}

static void client(void *data, const struct pw_client_info *info) {
	struct watch *w = data;
	if (!(info->change_mask & PW_CLIENT_CHANGE_MASK_PROPS))
		return;
	printf("C %u %" PRIu64, w->id, w->serial);
	field(get(info->props, PW_KEY_SEC_PID));
	putchar('\n');
}

static void link_info(void *data, const struct pw_link_info *info) {
	struct watch *w = data;
	printf("L %u %" PRIu64 " %u %u %u %u\n", w->id, w->serial,
	       info->output_node_id, info->output_port_id, info->input_node_id, info->input_port_id);
}

static int metadata(void *data, uint32_t subject, const char *key,
                    const char *type, const char *value) {
	struct watch *w = data;
	if (subject == PW_ID_CORE && (!key || !strcmp(key, default_key))) {
		printf("D %u", w->id);
		field(type && !strcmp(type, "Spa:String:JSON") ? value : NULL);
		putchar('\n');
	}
	return 0;
}

static const struct pw_node_events node_events = { PW_VERSION_NODE_EVENTS, .info = node };
static const struct pw_client_events client_events = { PW_VERSION_CLIENT_EVENTS, .info = client };
static const struct pw_port_events port_events = { PW_VERSION_PORT_EVENTS, .info = port };
static const struct pw_link_events link_events = { PW_VERSION_LINK_EVENTS, .info = link_info };
static const struct pw_metadata_events metadata_events = { PW_VERSION_METADATA_EVENTS, .property = metadata };

static void global(void *data, uint32_t id, uint32_t permissions,
                   const char *type, uint32_t version, const struct spa_dict *props) {
	struct observer *o = data;
	const void *events;
	char kind;
	uint32_t use_version;
	(void)permissions;
	if (!strcmp(type, PW_TYPE_INTERFACE_Node)) {
		kind = 'N'; events = &node_events; use_version = PW_VERSION_NODE;
	} else if (!strcmp(type, PW_TYPE_INTERFACE_Port)) {
		kind = 'P'; events = &port_events; use_version = PW_VERSION_PORT;
	} else if (!strcmp(type, PW_TYPE_INTERFACE_Client)) {
		kind = 'C'; events = &client_events; use_version = PW_VERSION_CLIENT;
	} else if (!strcmp(type, PW_TYPE_INTERFACE_Link)) {
		kind = 'L'; events = &link_events; use_version = PW_VERSION_LINK;
	} else if (!strcmp(type, PW_TYPE_INTERFACE_Metadata) &&
	           spa_streq(get(props, PW_KEY_METADATA_NAME), "default")) {
		kind = 'M'; events = &metadata_events; use_version = PW_VERSION_METADATA;
	} else {
		return;
	}
	if (o->count >= OBJECT_LIMIT)
		fail();
	struct watch *w = calloc(1, sizeof(*w));
	if (!w)
		fail();
	w->id = id;
	w->kind = kind;
	const char *serial = get(props, PW_KEY_OBJECT_SERIAL);
	if (serial && (serial[0] >= '0' && serial[0] <= '9')) {
		char *end;
		errno = 0;
		w->serial = strtoull(serial, &end, 10);
		if (errno || *end)
			fail();
	}
	printf("A %c %u\n", w->kind, w->id);
	w->proxy = pw_registry_bind(o->registry, id, type, SPA_MIN(use_version, version), 0);
	if (!w->proxy)
		fail();
	pw_proxy_add_object_listener(w->proxy, &w->events, events, w);
	spa_list_append(&o->objects, &w->item);
	++o->count;
}

static void removed(void *data, uint32_t id) {
	struct observer *o = data;
	struct watch *w;
	spa_list_for_each(w, &o->objects, item) {
		if (w->id != id)
			continue;
		printf("R %u\n", id);
		spa_hook_remove(&w->events);
		pw_proxy_destroy(w->proxy);
		spa_list_remove(&w->item);
		free(w);
		--o->count;
		return;
	}
}

static void command(void *data, int fd, uint32_t mask) {
	struct observer *o = data;
	char byte;
	(void)mask;
	ssize_t got = read(fd, &byte, 1);
	if (got == 0) {
		pw_main_loop_quit(o->loop);
		return;
	}
	if (got != 1 || byte != 'S' || o->barrier != -1)
		fail();
	o->barrier = pw_core_sync(o->core, PW_ID_CORE, 0);
	if (o->barrier < 0)
		fail();
}

static void done(void *data, uint32_t id, int seq) {
	struct observer *o = data;
	if (id == PW_ID_CORE && seq == o->barrier) {
		o->barrier = -1;
		puts("B");
	}
}

static void core_error(void *data, uint32_t id, int seq, int res, const char *message) {
	(void)data; (void)id; (void)seq; (void)res; (void)message;
	fail();
}

int main(int argc, char **argv) {
	struct observer o = { .barrier = -1 };
	struct spa_hook core_listener, registry_listener;
	static const struct pw_core_events core_events = {
		PW_VERSION_CORE_EVENTS, .done = done, .error = core_error,
	};
	static const struct pw_registry_events registry_events = {
		PW_VERSION_REGISTRY_EVENTS, .global = global, .global_remove = removed,
	};

	setlinebuf(stdout);
	spa_list_init(&o.objects);
	pw_init(&argc, &argv);
	if (argc > 1)
		default_key = argv[1];
	o.loop = pw_main_loop_new(NULL);
	if (!o.loop)
		fail();
	struct pw_loop *loop = pw_main_loop_get_loop(o.loop);
	struct pw_context *context = pw_context_new(loop, NULL, 0);
	if (!context || !(o.core = pw_context_connect(context, NULL, 0)))
		fail();
	pw_core_add_listener(o.core, &core_listener, &core_events, &o);
	o.registry = pw_core_get_registry(o.core, PW_VERSION_REGISTRY, 0);
	if (!o.registry || pw_registry_add_listener(o.registry, &registry_listener, &registry_events, &o) < 0)
		fail();
	if (!pw_loop_add_io(loop, STDIN_FILENO, SPA_IO_IN | SPA_IO_HUP, false, command, &o))
		fail();
	return pw_main_loop_run(o.loop) < 0 ? 1 : 0;
}
