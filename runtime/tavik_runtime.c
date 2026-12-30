#if !defined(_WIN32)
#  define _POSIX_C_SOURCE 200112L
#endif
#include "tavik_runtime.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#if defined(_WIN32)
#  include <malloc.h>
#endif

static void *tvk_default_alloc_impl(void *user_data, size_t size, size_t alignment) {
    (void)user_data;
#if defined(_WIN32)
    return _aligned_malloc(size, alignment);
#else
    void *ptr = NULL;
    if (posix_memalign(&ptr, alignment, size) != 0) return NULL;
    return ptr;
#endif
}

static void tvk_default_free_impl(void *user_data, void *ptr, size_t size,
                                  size_t alignment) {
    (void)user_data;
    (void)size;
    (void)alignment;
#if defined(_WIN32)
    _aligned_free(ptr);
#else
    free(ptr);
#endif
}

static void *tvk_default_realloc_impl(void *user_data, void *ptr,
                                      size_t old_size, size_t new_size,
                                      size_t alignment) {
    if (!ptr) return tvk_default_alloc_impl(user_data, new_size, alignment);
    void *next = tvk_default_alloc_impl(user_data, new_size, alignment);
    if (!next) return NULL;
    size_t copy = old_size < new_size ? old_size : new_size;
    if (copy > 0) memcpy(next, ptr, copy);
    tvk_default_free_impl(user_data, ptr, old_size, alignment);
    return next;
}

static const tvk_allocator TVK_DEFAULT_ALLOCATOR = {
    .alloc = tvk_default_alloc_impl,
    .realloc = tvk_default_realloc_impl,
    .free = tvk_default_free_impl,
    .user_data = NULL
};

static int tvk_normalize_alignment(size_t alignment, size_t *out) {
    if (alignment == 0) alignment = sizeof(void *);
    if ((alignment & (alignment - 1)) != 0) return 0;
    if (alignment < sizeof(void *)) alignment = sizeof(void *);
    *out = alignment;
    return 1;
}

static size_t tvk_normalize_size(size_t size) {
    return size == 0 ? 1 : size;
}

const char *tvk_status_name(tvk_status status) {
    switch (status) {
    case TVK_OK:
        return "TVK_OK";
    case TVK_ERR_INVALID_ARGUMENT:
        return "TVK_ERR_INVALID_ARGUMENT";
    case TVK_ERR_OUT_OF_MEMORY:
        return "TVK_ERR_OUT_OF_MEMORY";
    case TVK_ERR_OVERFLOW:
        return "TVK_ERR_OVERFLOW";
    case TVK_ERR_OUT_OF_BOUNDS:
        return "TVK_ERR_OUT_OF_BOUNDS";
    case TVK_ERR_INVALID_UTF8:
        return "TVK_ERR_INVALID_UTF8";
    default:
        return "TVK_UNKNOWN";
    }
}

void tvk_panic(const char *message, const char *file, uint32_t line) {
    fprintf(stderr, "Tavik panic at %s:%u: %s\n", file ? file : "<unknown>",
            (unsigned)line, message ? message : "unspecified failure");
    abort();
}

void *tvk_alloc(size_t size, size_t alignment) {
    size_t normalized;
    if (!tvk_normalize_alignment(alignment, &normalized)) return NULL;
    return tvk_default_alloc_impl(NULL, tvk_normalize_size(size), normalized);
}

void tvk_dealloc(void *ptr, size_t alignment) {
    (void)alignment;
#if defined(_WIN32)
    _aligned_free(ptr);
#else
    free(ptr);
#endif
}

tvk_allocator tvk_default_allocator(void) {
    return TVK_DEFAULT_ALLOCATOR;
}

void *tvk_allocator_alloc(const tvk_allocator *allocator, size_t size,
                          size_t alignment) {
    size_t normalized;
    if (!tvk_normalize_alignment(alignment, &normalized)) return NULL;
    const tvk_allocator *selected = allocator ? allocator : &TVK_DEFAULT_ALLOCATOR;
    if (!selected->alloc) return NULL;
    return selected->alloc(selected->user_data, tvk_normalize_size(size),
                           normalized);
}

void *tvk_allocator_realloc(const tvk_allocator *allocator, void *ptr,
                            size_t old_size, size_t new_size, size_t alignment) {
    size_t normalized;
    if (!tvk_normalize_alignment(alignment, &normalized)) return NULL;
    const tvk_allocator *selected = allocator ? allocator : &TVK_DEFAULT_ALLOCATOR;
    size_t size = tvk_normalize_size(new_size);
    if (!ptr) {
        if (!selected->alloc) return NULL;
        return selected->alloc(selected->user_data, size, normalized);
    }
    if (!selected->realloc) return NULL;
    return selected->realloc(selected->user_data, ptr, old_size, size,
                             normalized);
}

void tvk_allocator_free(const tvk_allocator *allocator, void *ptr, size_t size,
                        size_t alignment) {
    if (!ptr) return;
    size_t normalized;
    if (!tvk_normalize_alignment(alignment, &normalized)) return;
    const tvk_allocator *selected = allocator ? allocator : &TVK_DEFAULT_ALLOCATOR;
    if (!selected->free) return;
    selected->free(selected->user_data, ptr, tvk_normalize_size(size),
                   normalized);
}

tvk_strview tvk_strview_from_cstr(const char *cstr) {
    tvk_strview view;
    if (!cstr) {
        view.data = NULL;
        view.length = 0;
        return view;
    }
    view.data = (const uint8_t *)cstr;
    view.length = strlen(cstr);
    return view;
}

tvk_strview tvk_strview_from_bytes(const uint8_t *data, size_t length) {
    tvk_strview view;
    if (!data) {
        view.data = NULL;
        view.length = 0;
        return view;
    }
    view.data = data;
    view.length = length;
    return view;
}

tvk_status tvk_strview_slice(tvk_strview view, size_t offset, size_t length,
                             tvk_strview *out) {
    if (!out) return TVK_ERR_INVALID_ARGUMENT;
    if (view.length > 0 && !view.data) return TVK_ERR_INVALID_ARGUMENT;
    if (offset > view.length || length > view.length - offset) {
        return TVK_ERR_OUT_OF_BOUNDS;
    }
    out->data = view.data ? view.data + offset : NULL;
    out->length = length;
    return TVK_OK;
}

tvk_status tvk_strview_concat(tvk_strview left, tvk_strview right,
                              uint8_t *destination,
                              size_t destination_capacity, tvk_strview *out) {
    if (!out) return TVK_ERR_INVALID_ARGUMENT;
    if ((left.length > 0 && !left.data) || (right.length > 0 && !right.data)) {
        return TVK_ERR_INVALID_ARGUMENT;
    }
    if (left.length > SIZE_MAX - right.length) return TVK_ERR_OVERFLOW;
    size_t total = left.length + right.length;
    if (total > destination_capacity) return TVK_ERR_OUT_OF_BOUNDS;
    if (total > 0 && !destination) return TVK_ERR_INVALID_ARGUMENT;
    if (left.length > 0) memcpy(destination, left.data, left.length);
    if (right.length > 0) memcpy(destination + left.length, right.data, right.length);
    out->data = destination;
    out->length = total;
    return TVK_OK;
}

int tvk_strview_equal(tvk_strview left, tvk_strview right) {
    if (left.length != right.length) return 0;
    if (left.length == 0) return 1;
    if (!left.data || !right.data) return 0;
    return memcmp(left.data, right.data, left.length) == 0;
}

int tvk_strview_compare(tvk_strview left, tvk_strview right) {
    size_t min_length = left.length < right.length ? left.length : right.length;
    if (min_length > 0) {
        int cmp = memcmp(left.data, right.data, min_length);
        if (cmp < 0) return -1;
        if (cmp > 0) return 1;
    }
    if (left.length < right.length) return -1;
    if (left.length > right.length) return 1;
    return 0;
}

uint64_t tvk_strview_hash(tvk_strview view) {
    uint64_t hash = UINT64_C(14695981039346656037);
    for (size_t i = 0; i < view.length; ++i) {
        hash ^= (uint64_t)view.data[i];
        hash *= UINT64_C(1099511628211);
    }
    return hash;
}

static int tvk_utf8_scan(const uint8_t *data, size_t length, size_t *out_count) {
    size_t i = 0;
    size_t count = 0;
    while (i < length) {
        uint8_t first = data[i];
        if (first < 0x80) {
            i += 1;
        } else if (first >= 0xC2 && first <= 0xDF) {
            if (length - i < 2) return 0;
            uint8_t second = data[i + 1];
            if ((second & 0xC0) != 0x80) return 0;
            i += 2;
        } else if (first >= 0xE0 && first <= 0xEF) {
            if (length - i < 3) return 0;
            uint8_t second = data[i + 1];
            uint8_t third = data[i + 2];
            if ((second & 0xC0) != 0x80 || (third & 0xC0) != 0x80) return 0;
            if (first == 0xE0 && second < 0xA0) return 0;
            if (first == 0xED && second > 0x9F) return 0;
            i += 3;
        } else if (first >= 0xF0 && first <= 0xF4) {
            if (length - i < 4) return 0;
            uint8_t second = data[i + 1];
            uint8_t third = data[i + 2];
            uint8_t fourth = data[i + 3];
            if ((second & 0xC0) != 0x80 || (third & 0xC0) != 0x80 ||
                (fourth & 0xC0) != 0x80) {
                return 0;
            }
            if (first == 0xF0 && second < 0x90) return 0;
            if (first == 0xF4 && second > 0x8F) return 0;
            i += 4;
        } else {
            return 0;
        }
        ++count;
    }
    if (out_count) *out_count = count;
    return 1;
}

int tvk_strview_utf8_valid(tvk_strview view) {
    if (view.length == 0) return 1;
    if (!view.data) return 0;
    return tvk_utf8_scan(view.data, view.length, NULL);
}

tvk_status tvk_strview_utf8_codepoint_count(tvk_strview view,
                                            size_t *out_count) {
    if (!out_count) return TVK_ERR_INVALID_ARGUMENT;
    if (view.length > 0 && !view.data) return TVK_ERR_INVALID_ARGUMENT;
    size_t count = 0;
    if (!tvk_utf8_scan(view.data, view.length, &count)) {
        return TVK_ERR_INVALID_UTF8;
    }
    *out_count = count;
    return TVK_OK;
}

int tvk_buffer_reserve(tvk_buffer *buffer, size_t capacity) {
    if (!buffer) return 0;
    if (capacity <= buffer->capacity) return 1;
    size_t next = buffer->capacity ? buffer->capacity : 16;
    while (next < capacity) {
        if (next > SIZE_MAX / 2) {
            next = capacity;
            break;
        }
        next *= 2;
    }
    void *data = realloc(buffer->data, next);
    if (!data) return 0;
    buffer->data = (uint8_t *)data;
    buffer->capacity = next;
    return 1;
}

tvk_status tvk_buffer_append(tvk_buffer *buffer, const uint8_t *data,
                             size_t length) {
    if (!buffer) return TVK_ERR_INVALID_ARGUMENT;
    if (length == 0) return TVK_OK;
    if (!data) return TVK_ERR_INVALID_ARGUMENT;
    if (length > SIZE_MAX - buffer->length) return TVK_ERR_OVERFLOW;
    size_t new_length = buffer->length + length;
    if (!tvk_buffer_reserve(buffer, new_length)) return TVK_ERR_OUT_OF_MEMORY;
    memcpy(buffer->data + buffer->length, data, length);
    buffer->length = new_length;
    return TVK_OK;
}

tvk_status tvk_buffer_append_byte(tvk_buffer *buffer, uint8_t byte) {
    return tvk_buffer_append(buffer, &byte, 1);
}

void tvk_buffer_clear(tvk_buffer *buffer) {
    if (buffer) buffer->length = 0;
}

void tvk_buffer_reset(tvk_buffer *buffer) {
    if (!buffer) return;
    free(buffer->data);
    buffer->data = NULL;
    buffer->length = 0;
    buffer->capacity = 0;
}

void tvk_buffer_destroy(tvk_buffer *buffer) {
    tvk_buffer_reset(buffer);
}

tvk_strview tvk_buffer_as_strview(const tvk_buffer *buffer) {
    tvk_strview view;
    if (!buffer) {
        view.data = NULL;
        view.length = 0;
        return view;
    }
    view.data = buffer->data;
    view.length = buffer->length;
    return view;
}
