#include "tavik_runtime.h"
#include <assert.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

typedef struct test_allocator_state {
    size_t alloc_calls;
    size_t realloc_calls;
    size_t free_calls;
    size_t last_alloc_size;
    size_t last_alignment;
    size_t last_free_size;
    size_t last_free_alignment;
    int fail_alloc;
    int fail_realloc;
} test_allocator_state;

static void test_backend_free(void *ptr) {
    if (!ptr) return;
    free(((void **)ptr)[-1]);
}

static void *test_backend_alloc(size_t size, size_t alignment) {
    size_t total = size + alignment - 1 + sizeof(void *);
    void *raw = malloc(total);
    if (!raw) return NULL;
    uintptr_t base = (uintptr_t)raw + sizeof(void *);
    uintptr_t aligned = (base + alignment - 1) & ~(uintptr_t)(alignment - 1);
    ((void **)aligned)[-1] = raw;
    return (void *)aligned;
}

static void *test_alloc_cb(void *user_data, size_t size, size_t alignment) {
    test_allocator_state *state = (test_allocator_state *)user_data;
    state->alloc_calls++;
    state->last_alloc_size = size;
    state->last_alignment = alignment;
    if (state->fail_alloc) return NULL;
    return test_backend_alloc(size, alignment);
}

static void *test_realloc_cb(void *user_data, void *ptr, size_t old_size,
                             size_t new_size, size_t alignment) {
    test_allocator_state *state = (test_allocator_state *)user_data;
    state->realloc_calls++;
    state->last_alloc_size = new_size;
    state->last_alignment = alignment;
    if (state->fail_realloc) return NULL;
    void *next = test_backend_alloc(new_size, alignment);
    if (!next) return NULL;
    size_t copy = old_size < new_size ? old_size : new_size;
    if (copy > 0) memcpy(next, ptr, copy);
    test_backend_free(ptr);
    return next;
}

static void test_free_cb(void *user_data, void *ptr, size_t size,
                         size_t alignment) {
    test_allocator_state *state = (test_allocator_state *)user_data;
    state->free_calls++;
    state->last_free_size = size;
    state->last_free_alignment = alignment;
    test_backend_free(ptr);
}

static void expect_utf8_valid(const uint8_t *data, size_t length,
                              size_t expected_count) {
    tvk_strview view = tvk_strview_from_bytes(data, length);
    size_t count = SIZE_MAX;
    assert(tvk_strview_utf8_valid(view) == 1);
    assert(tvk_strview_utf8_codepoint_count(view, &count) == TVK_OK);
    assert(count == expected_count);
}

static void expect_utf8_invalid(const uint8_t *data, size_t length) {
    tvk_strview view = { data, length };
    size_t count = 12345;
    assert(tvk_strview_utf8_valid(view) == 0);
    assert(tvk_strview_utf8_codepoint_count(view, &count) ==
           TVK_ERR_INVALID_UTF8);
    assert(count == 12345);
}

static void test_status(void) {
    assert(strcmp(tvk_status_name(TVK_OK), "TVK_OK") == 0);
    assert(strcmp(tvk_status_name(TVK_ERR_INVALID_ARGUMENT),
                  "TVK_ERR_INVALID_ARGUMENT") == 0);
    assert(strcmp(tvk_status_name(TVK_ERR_OUT_OF_MEMORY),
                  "TVK_ERR_OUT_OF_MEMORY") == 0);
    assert(strcmp(tvk_status_name(TVK_ERR_OVERFLOW), "TVK_ERR_OVERFLOW") == 0);
    assert(strcmp(tvk_status_name(TVK_ERR_OUT_OF_BOUNDS),
                  "TVK_ERR_OUT_OF_BOUNDS") == 0);
    assert(strcmp(tvk_status_name(TVK_ERR_INVALID_UTF8),
                  "TVK_ERR_INVALID_UTF8") == 0);
    assert(strcmp(tvk_status_name((tvk_status)99), "TVK_UNKNOWN") == 0);
}

static void test_legacy_alloc(void) {
    void *p = tvk_alloc(64, 16);
    assert(p != NULL);
    assert(((uintptr_t)p % 16) == 0);
    memset(p, 0x5A, 64);
    tvk_dealloc(p, 16);

    void *zero = tvk_alloc(0, 0);
    assert(zero != NULL);
    assert(((uintptr_t)zero % sizeof(void *)) == 0);
    *(uint8_t *)zero = 0xA5;
    tvk_dealloc(zero, 0);

    void *aligned = tvk_alloc(8, 128);
    assert(aligned != NULL);
    assert(((uintptr_t)aligned % 128) == 0);
    tvk_dealloc(aligned, 128);

    assert(tvk_alloc(16, 3) == NULL);
    assert(tvk_alloc(16, 24) == NULL);
    assert(tvk_alloc(SIZE_MAX, 16) == NULL);
    tvk_dealloc(NULL, 16);
}

static void test_allocators(void) {
    tvk_allocator def = tvk_default_allocator();
    assert(def.alloc != NULL);
    assert(def.realloc != NULL);
    assert(def.free != NULL);
    assert(def.user_data == NULL);

    uint8_t *buf = (uint8_t *)tvk_allocator_alloc(NULL, 8, 64);
    assert(buf != NULL);
    assert(((uintptr_t)buf % 64) == 0);
    memcpy(buf, "abcdefgh", 8);
    uint8_t *grown = (uint8_t *)tvk_allocator_realloc(NULL, buf, 8, 32, 64);
    assert(grown != NULL);
    assert(((uintptr_t)grown % 64) == 0);
    assert(memcmp(grown, "abcdefgh", 8) == 0);
    uint8_t *failed = (uint8_t *)tvk_allocator_realloc(NULL, grown, 32,
                                                       SIZE_MAX, 64);
    assert(failed == NULL);
    assert(memcmp(grown, "abcdefgh", 8) == 0);
    tvk_allocator_free(NULL, grown, 32, 64);

    void *defp = tvk_allocator_alloc(&def, 0, 0);
    assert(defp != NULL);
    assert(((uintptr_t)defp % sizeof(void *)) == 0);
    tvk_allocator_free(&def, defp, 0, 0);

    test_allocator_state state;
    memset(&state, 0, sizeof(state));
    tvk_allocator alloc = {
        .alloc = test_alloc_cb,
        .realloc = test_realloc_cb,
        .free = test_free_cb,
        .user_data = &state
    };

    uint8_t *p = (uint8_t *)tvk_allocator_alloc(&alloc, 0, 16);
    assert(p != NULL);
    assert(((uintptr_t)p % 16) == 0);
    assert(state.alloc_calls == 1);
    assert(state.last_alloc_size == 1);
    assert(state.last_alignment == 16);
    p[0] = 0xAB;

    size_t calls = state.alloc_calls;
    assert(tvk_allocator_alloc(&alloc, 8, 24) == NULL);
    assert(state.alloc_calls == calls);

    tvk_allocator_free(&alloc, p, 0, 16);
    assert(state.free_calls == 1);
    assert(state.last_free_size == 1);
    assert(state.last_free_alignment == 16);

    uint8_t *q = (uint8_t *)tvk_allocator_alloc(&alloc, 4, 32);
    assert(q != NULL);
    assert(((uintptr_t)q % 32) == 0);
    memcpy(q, "test", 4);
    assert(state.alloc_calls == calls + 1);

    uint8_t *q2 = (uint8_t *)tvk_allocator_realloc(&alloc, q, 4, 8, 32);
    assert(q2 != NULL);
    assert(((uintptr_t)q2 % 32) == 0);
    assert(memcmp(q2, "test", 4) == 0);
    assert(state.realloc_calls == 1);
    assert(state.last_alloc_size == 8);
    assert(state.last_alignment == 32);

    state.fail_realloc = 1;
    assert(tvk_allocator_realloc(&alloc, q2, 8, 16, 32) == NULL);
    assert(state.realloc_calls == 2);
    state.fail_realloc = 0;
    assert(memcmp(q2, "test", 4) == 0);
    tvk_allocator_free(&alloc, q2, 8, 32);
    assert(state.free_calls == 2);
    assert(state.last_free_size == 8);
    assert(state.last_free_alignment == 32);

    state.fail_alloc = 1;
    assert(tvk_allocator_alloc(&alloc, 16, 16) == NULL);
    state.fail_alloc = 0;

    size_t before_alloc = state.alloc_calls;
    size_t before_realloc = state.realloc_calls;
    uint8_t *fresh = (uint8_t *)tvk_allocator_realloc(&alloc, NULL, 0, 3, 16);
    assert(fresh != NULL);
    assert(state.alloc_calls == before_alloc + 1);
    assert(state.realloc_calls == before_realloc);
    tvk_allocator_free(&alloc, fresh, 3, 16);

    size_t before_free = state.free_calls;
    tvk_allocator_free(&alloc, NULL, 0, 16);
    assert(state.free_calls == before_free);

    tvk_allocator missing;
    memset(&missing, 0, sizeof(missing));
    missing.user_data = &state;
    assert(tvk_allocator_alloc(&missing, 8, 16) == NULL);
    int dummy = 0;
    assert(tvk_allocator_realloc(&missing, &dummy, 4, 8, 16) == NULL);
    tvk_allocator_free(&missing, &dummy, sizeof(dummy), 16);
}

static void test_strview_basic(void) {
    const uint8_t a[] = { 't', 'v', 'k' };
    tvk_strview x = { a, sizeof(a) }, y = { a, sizeof(a) };
    assert(tvk_strview_equal(x, y));

    tvk_strview empty = tvk_strview_from_cstr(NULL);
    assert(empty.data == NULL && empty.length == 0);
    tvk_strview hello = tvk_strview_from_cstr("hello");
    assert(hello.length == 5 && memcmp(hello.data, "hello", 5) == 0);

    const uint8_t raw[] = { 0, 1, 2, 0xFF };
    tvk_strview raw_view = tvk_strview_from_bytes(raw, sizeof(raw));
    assert(raw_view.data == raw && raw_view.length == sizeof(raw));
    tvk_strview empty_raw = tvk_strview_from_bytes(raw, 0);
    assert(empty_raw.data == raw && empty_raw.length == 0);
    tvk_strview null_bytes = tvk_strview_from_bytes(NULL, 5);
    assert(null_bytes.data == NULL && null_bytes.length == 0);

    tvk_strview ab = tvk_strview_from_cstr("abc");
    tvk_strview ac = tvk_strview_from_cstr("abd");
    tvk_strview a_prefix = tvk_strview_from_cstr("ab");
    tvk_strview empty2 = tvk_strview_from_cstr("");
    assert(tvk_strview_equal(empty, empty2));
    assert(!tvk_strview_equal(ab, ac));
    assert(tvk_strview_compare(ab, ab) == 0);
    assert(tvk_strview_compare(a_prefix, ab) < 0);
    assert(tvk_strview_compare(ab, ac) < 0);
    assert(tvk_strview_compare(ac, ab) > 0);
    assert(tvk_strview_compare(empty, a_prefix) < 0);
    assert(tvk_strview_compare(a_prefix, empty) > 0);

    const uint8_t nul_a[] = { 'a', 0, 'b' };
    const uint8_t nul_b[] = { 'a', 0, 'c' };
    tvk_strview na = { nul_a, sizeof(nul_a) };
    tvk_strview nb = { nul_b, sizeof(nul_b) };
    assert(!tvk_strview_equal(na, nb));
    assert(tvk_strview_compare(na, nb) < 0);
    assert(!tvk_strview_equal(x, (tvk_strview){ NULL, sizeof(a) }));
}

static void test_strview_slice_concat(void) {
    tvk_strview hello = tvk_strview_from_cstr("hello");
    tvk_strview sub = { NULL, 0 };
    assert(tvk_strview_slice(hello, 1, 3, &sub) == TVK_OK);
    assert(sub.length == 3 && sub.data == hello.data + 1);
    assert(memcmp(sub.data, "ell", 3) == 0);

    assert(tvk_strview_slice(hello, 5, 0, &sub) == TVK_OK);
    assert(sub.length == 0 && sub.data == hello.data + 5);

    const uint8_t marker[] = { 9 };
    tvk_strview sentinel = { marker, sizeof(marker) };
    sub = sentinel;
    assert(tvk_strview_slice(hello, 6, 0, &sub) == TVK_ERR_OUT_OF_BOUNDS);
    assert(sub.data == sentinel.data && sub.length == sentinel.length);
    assert(tvk_strview_slice(hello, 2, 4, &sub) == TVK_ERR_OUT_OF_BOUNDS);
    assert(sub.data == sentinel.data && sub.length == sentinel.length);
    assert(tvk_strview_slice(hello, 0, SIZE_MAX, &sub) ==
           TVK_ERR_OUT_OF_BOUNDS);
    assert(sub.data == sentinel.data && sub.length == sentinel.length);
    assert(tvk_strview_slice(hello, SIZE_MAX, 1, &sub) ==
           TVK_ERR_OUT_OF_BOUNDS);
    assert(tvk_strview_slice(hello, 0, 0, NULL) == TVK_ERR_INVALID_ARGUMENT);
    assert(tvk_strview_slice((tvk_strview){ NULL, 2 }, 0, 0, &sub) ==
           TVK_ERR_INVALID_ARGUMENT);

    tvk_strview empty = tvk_strview_from_cstr("");
    assert(tvk_strview_slice(empty, 0, 0, &sub) == TVK_OK);
    assert(sub.data == empty.data && sub.length == 0);
    tvk_strview null_empty = { NULL, 0 };
    assert(tvk_strview_slice(null_empty, 0, 0, &sub) == TVK_OK);
    assert(sub.data == NULL && sub.length == 0);

    uint8_t dest[8];
    assert(tvk_strview_concat(tvk_strview_from_cstr("ab"),
                              tvk_strview_from_cstr("cde"), dest, sizeof(dest),
                              &sub) == TVK_OK);
    assert(sub.data == dest && sub.length == 5);
    assert(memcmp(dest, "abcde", 5) == 0);

    assert(tvk_strview_concat(empty, empty, NULL, 0, &sub) == TVK_OK);
    assert(sub.data == NULL && sub.length == 0);

    sub = sentinel;
    assert(tvk_strview_concat(tvk_strview_from_cstr("abc"),
                              tvk_strview_from_cstr("de"), dest, 4, &sub) ==
           TVK_ERR_OUT_OF_BOUNDS);
    assert(sub.data == sentinel.data && sub.length == sentinel.length);
    assert(tvk_strview_concat(tvk_strview_from_cstr("abc"),
                              tvk_strview_from_cstr("de"), NULL, 5, &sub) ==
           TVK_ERR_INVALID_ARGUMENT);
    assert(tvk_strview_concat(tvk_strview_from_cstr("abc"), empty, dest,
                              sizeof(dest), NULL) == TVK_ERR_INVALID_ARGUMENT);

    tvk_strview broken = { NULL, 1 };
    assert(tvk_strview_concat(broken, empty, dest, sizeof(dest), &sub) ==
           TVK_ERR_INVALID_ARGUMENT);
    assert(tvk_strview_concat(empty, broken, dest, sizeof(dest), &sub) ==
           TVK_ERR_INVALID_ARGUMENT);

    tvk_strview huge_left = { dest, SIZE_MAX };
    tvk_strview one = { dest, 1 };
    sub = sentinel;
    assert(tvk_strview_concat(huge_left, one, dest, sizeof(dest), &sub) ==
           TVK_ERR_OVERFLOW);
    assert(sub.data == sentinel.data && sub.length == sentinel.length);
}

static void test_strview_hash(void) {
    assert(tvk_strview_hash(tvk_strview_from_cstr("")) ==
           UINT64_C(0xcbf29ce484222325));
    assert(tvk_strview_hash(tvk_strview_from_cstr("a")) ==
           UINT64_C(0xaf63dc4c8601ec8c));
    assert(tvk_strview_hash(tvk_strview_from_cstr("foobar")) ==
           UINT64_C(0x85944171f73967e8));
    assert(tvk_strview_hash((tvk_strview){ NULL, 0 }) ==
           UINT64_C(0xcbf29ce484222325));

    const uint8_t h1[] = { 'a', 0, 'b' };
    const uint8_t h2[] = { 'a', 0, 'b' };
    assert(tvk_strview_hash(tvk_strview_from_bytes(h1, sizeof(h1))) ==
           tvk_strview_hash(tvk_strview_from_bytes(h2, sizeof(h2))));
}

static void test_utf8(void) {
    static const uint8_t ascii[] = "hello";
    static const uint8_t two[] = { 0xC3, 0xA9 };
    static const uint8_t three[] = { 0xE2, 0x82, 0xAC };
    static const uint8_t four[] = { 0xF0, 0x9F, 0x98, 0x80 };
    static const uint8_t min_two[] = { 0xC2, 0x80 };
    static const uint8_t max_two[] = { 0xDF, 0xBF };
    static const uint8_t min_three[] = { 0xE0, 0xA0, 0x80 };
    static const uint8_t max_three_before_surrogate[] = { 0xED, 0x9F, 0xBF };
    static const uint8_t min_after_surrogate[] = { 0xEE, 0x80, 0x80 };
    static const uint8_t max_three[] = { 0xEF, 0xBF, 0xBF };
    static const uint8_t min_four[] = { 0xF0, 0x90, 0x80, 0x80 };
    static const uint8_t max_four[] = { 0xF4, 0x8F, 0xBF, 0xBF };
    static const uint8_t mixed[] = {
        'a', 0xC3, 0xA9, 0xE2, 0x82, 0xAC, 0xF0, 0x9F, 0x98, 0x80, 0x00
    };

    expect_utf8_valid(NULL, 0, 0);
    expect_utf8_valid(ascii, sizeof(ascii) - 1, 5);
    expect_utf8_valid(two, sizeof(two), 1);
    expect_utf8_valid(three, sizeof(three), 1);
    expect_utf8_valid(four, sizeof(four), 1);
    expect_utf8_valid(min_two, sizeof(min_two), 1);
    expect_utf8_valid(max_two, sizeof(max_two), 1);
    expect_utf8_valid(min_three, sizeof(min_three), 1);
    expect_utf8_valid(max_three_before_surrogate,
                      sizeof(max_three_before_surrogate), 1);
    expect_utf8_valid(min_after_surrogate, sizeof(min_after_surrogate), 1);
    expect_utf8_valid(max_three, sizeof(max_three), 1);
    expect_utf8_valid(min_four, sizeof(min_four), 1);
    expect_utf8_valid(max_four, sizeof(max_four), 1);
    expect_utf8_valid(mixed, sizeof(mixed), 5);

    static const uint8_t bad_lone_cont[] = { 0x80 };
    static const uint8_t bad_c0[] = { 0xC0, 0x80 };
    static const uint8_t bad_c1[] = { 0xC1, 0xBF };
    static const uint8_t bad_overlong_three[] = { 0xE0, 0x9F, 0xBF };
    static const uint8_t bad_surrogate_low[] = { 0xED, 0xA0, 0x80 };
    static const uint8_t bad_surrogate_high[] = { 0xED, 0xBF, 0xBF };
    static const uint8_t bad_overlong_four[] = { 0xF0, 0x8F, 0xBF, 0xBF };
    static const uint8_t bad_above_max[] = { 0xF4, 0x90, 0x80, 0x80 };
    static const uint8_t bad_f5[] = { 0xF5, 0x80, 0x80, 0x80 };
    static const uint8_t bad_fe[] = { 0xFE };
    static const uint8_t bad_ff[] = { 0xFF };
    static const uint8_t bad_trunc_two[] = { 0xC3 };
    static const uint8_t bad_trunc_three_a[] = { 0xE2 };
    static const uint8_t bad_trunc_three_b[] = { 0xE2, 0x82 };
    static const uint8_t bad_trunc_four_a[] = { 0xF0 };
    static const uint8_t bad_trunc_four_b[] = { 0xF0, 0x9F };
    static const uint8_t bad_trunc_four_c[] = { 0xF0, 0x9F, 0x98 };
    static const uint8_t bad_cont_two[] = { 0xC2, 0x20 };
    static const uint8_t bad_cont_three[] = { 0xE2, 0x28, 0xA1 };
    static const uint8_t bad_cont_four[] = { 0xF0, 0x28, 0x8C, 0xBC };

    expect_utf8_invalid(bad_lone_cont, sizeof(bad_lone_cont));
    expect_utf8_invalid(bad_c0, sizeof(bad_c0));
    expect_utf8_invalid(bad_c1, sizeof(bad_c1));
    expect_utf8_invalid(bad_overlong_three, sizeof(bad_overlong_three));
    expect_utf8_invalid(bad_surrogate_low, sizeof(bad_surrogate_low));
    expect_utf8_invalid(bad_surrogate_high, sizeof(bad_surrogate_high));
    expect_utf8_invalid(bad_overlong_four, sizeof(bad_overlong_four));
    expect_utf8_invalid(bad_above_max, sizeof(bad_above_max));
    expect_utf8_invalid(bad_f5, sizeof(bad_f5));
    expect_utf8_invalid(bad_fe, sizeof(bad_fe));
    expect_utf8_invalid(bad_ff, sizeof(bad_ff));
    expect_utf8_invalid(bad_trunc_two, sizeof(bad_trunc_two));
    expect_utf8_invalid(bad_trunc_three_a, sizeof(bad_trunc_three_a));
    expect_utf8_invalid(bad_trunc_three_b, sizeof(bad_trunc_three_b));
    expect_utf8_invalid(bad_trunc_four_a, sizeof(bad_trunc_four_a));
    expect_utf8_invalid(bad_trunc_four_b, sizeof(bad_trunc_four_b));
    expect_utf8_invalid(bad_trunc_four_c, sizeof(bad_trunc_four_c));
    expect_utf8_invalid(bad_cont_two, sizeof(bad_cont_two));
    expect_utf8_invalid(bad_cont_three, sizeof(bad_cont_three));
    expect_utf8_invalid(bad_cont_four, sizeof(bad_cont_four));

    size_t count = 777;
    tvk_strview null_view = { NULL, 3 };
    assert(tvk_strview_utf8_valid(null_view) == 0);
    assert(tvk_strview_utf8_codepoint_count(null_view, &count) ==
           TVK_ERR_INVALID_ARGUMENT);
    assert(count == 777);
    assert(tvk_strview_utf8_codepoint_count(tvk_strview_from_cstr(""), NULL) ==
           TVK_ERR_INVALID_ARGUMENT);
    assert(tvk_strview_utf8_codepoint_count(tvk_strview_from_cstr(""), &count) ==
           TVK_OK);
    assert(count == 0);
}

static void test_buffer(void) {
    const uint8_t raw[] = { 1, 2, 3 };
    tvk_buffer empty = { 0 };
    assert(tvk_buffer_reserve(&empty, 0) == 1);
    assert(empty.data == NULL && empty.length == 0 && empty.capacity == 0);
    assert(tvk_buffer_reserve(NULL, 16) == 0);
    assert(tvk_buffer_append(NULL, raw, 1) == TVK_ERR_INVALID_ARGUMENT);
    assert(tvk_buffer_append_byte(NULL, 0) == TVK_ERR_INVALID_ARGUMENT);
    assert(tvk_buffer_append(&empty, NULL, 0) == TVK_OK);
    assert(empty.data == NULL && empty.length == 0);
    assert(tvk_buffer_append(&empty, NULL, 1) == TVK_ERR_INVALID_ARGUMENT);

    tvk_buffer b = { 0 };
    assert(tvk_buffer_reserve(&b, 128));
    assert(b.capacity >= 128 && b.length == 0 && b.data != NULL);
    assert(tvk_buffer_append_byte(&b, 'A') == TVK_OK);
    assert(b.length == 1 && b.data[0] == 'A');
    const uint8_t bc[] = { 'b', 'c' };
    assert(tvk_buffer_append(&b, bc, sizeof(bc)) == TVK_OK);
    assert(b.length == 3 && memcmp(b.data, "Abc", 3) == 0);

    tvk_strview view = tvk_buffer_as_strview(&b);
    assert(view.data == b.data && view.length == 3);
    assert(memcmp(view.data, "Abc", 3) == 0);
    tvk_strview null_view = tvk_buffer_as_strview(NULL);
    assert(null_view.data == NULL && null_view.length == 0);

    uint8_t marker = 0x7E;
    tvk_buffer sentinel = { &marker, 1, 1 };
    assert(tvk_buffer_append(&sentinel, NULL, 2) == TVK_ERR_INVALID_ARGUMENT);
    assert(sentinel.data == &marker && sentinel.length == 1 &&
           sentinel.capacity == 1);

    tvk_buffer big = { 0 };
    for (size_t i = 0; i < 10000; ++i) {
        assert(tvk_buffer_append_byte(&big, (uint8_t)(i & 0xFF)) == TVK_OK);
        assert(big.length == i + 1);
    }
    assert(big.capacity >= 10000);
    for (size_t i = 0; i < 10000; ++i) {
        assert(big.data[i] == (uint8_t)(i & 0xFF));
    }

    uint8_t *kept_data = big.data;
    size_t kept_capacity = big.capacity;
    tvk_buffer_clear(&big);
    assert(big.data == kept_data && big.capacity == kept_capacity &&
           big.length == 0);
    assert(tvk_buffer_append_byte(&big, 0x7F) == TVK_OK);
    assert(big.length == 1 && big.data[0] == 0x7F);

    tvk_buffer_reset(&big);
    assert(big.data == NULL && big.length == 0 && big.capacity == 0);
    tvk_buffer_clear(NULL);
    tvk_buffer_reset(NULL);
    tvk_buffer_destroy(NULL);

    tvk_buffer overflow = { 0 };
    overflow.length = SIZE_MAX - 1;
    overflow.capacity = SIZE_MAX - 1;
    const uint8_t two[2] = { 1, 2 };
    assert(tvk_buffer_append(&overflow, two, 2) == TVK_ERR_OVERFLOW);
    assert(overflow.length == SIZE_MAX - 1 && overflow.data == NULL);
    overflow.length = SIZE_MAX;
    assert(tvk_buffer_append_byte(&overflow, 9) == TVK_ERR_OVERFLOW);
    assert(overflow.length == SIZE_MAX && overflow.data == NULL);

    tvk_buffer oom = { 0 };
    assert(tvk_buffer_append_byte(&oom, 0x11) == TVK_OK);
    uint8_t *orig_data = oom.data;
    size_t orig_length = oom.length;
    size_t orig_capacity = oom.capacity;
    const uint8_t *dummy = raw;
    assert(tvk_buffer_append(&oom, dummy, SIZE_MAX - 1) ==
           TVK_ERR_OUT_OF_MEMORY);
    assert(oom.data == orig_data && oom.length == orig_length &&
           oom.capacity == orig_capacity && oom.data[0] == 0x11);
    assert(tvk_buffer_reserve(&oom, SIZE_MAX) == 0);
    assert(oom.data == orig_data && oom.length == orig_length &&
           oom.capacity == orig_capacity && oom.data[0] == 0x11);
    tvk_buffer_destroy(&oom);
    assert(oom.data == NULL && oom.length == 0 && oom.capacity == 0);
    tvk_buffer_destroy(&oom);

    tvk_buffer_destroy(&b);
    assert(b.data == NULL && b.length == 0 && b.capacity == 0);
}

int main(void) {
    test_status();
    test_legacy_alloc();
    test_allocators();
    test_strview_basic();
    test_strview_slice_concat();
    test_strview_hash();
    test_utf8();
    test_buffer();
    return 0;
}
