#define main ai_mirror_input_main
#include "ai_mirror_input.c"
#undef main
#include <assert.h>

int main(void) {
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
