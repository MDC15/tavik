#ifndef TAVIK_RUNTIME_H
#define TAVIK_RUNTIME_H
#include <stddef.h>
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif

#if defined(_WIN32)
#  define TVK_API __declspec(dllexport)
#else
#  define TVK_API __attribute__((visibility("default")))
#endif

typedef enum tvk_status {
    TVK_OK = 0,
    TVK_ERR_INVALID_ARGUMENT = 1,
    TVK_ERR_OUT_OF_MEMORY = 2,
    TVK_ERR_OVERFLOW = 3,
    TVK_ERR_OUT_OF_BOUNDS = 4,
    TVK_ERR_INVALID_UTF8 = 5
} tvk_status;

typedef struct tvk_strview {
    const uint8_t *data;
    size_t length;
} tvk_strview;

typedef struct tvk_buffer {
    uint8_t *data;
    size_t length;
    size_t capacity;
} tvk_buffer;

typedef void *(*tvk_alloc_fn)(void *user_data, size_t size, size_t alignment);
typedef void *(*tvk_realloc_fn)(void *user_data, void *ptr, size_t old_size,
                                size_t new_size, size_t alignment);
typedef void (*tvk_free_fn)(void *user_data, void *ptr, size_t size,
                            size_t alignment);

typedef struct tvk_allocator {
    tvk_alloc_fn alloc;
    tvk_realloc_fn realloc;
    tvk_free_fn free;
    void *user_data;
} tvk_allocator;

TVK_API const char *tvk_status_name(tvk_status status);

TVK_API void tvk_panic(const char *message, const char *file, uint32_t line);
TVK_API void *tvk_alloc(size_t size, size_t alignment);
TVK_API void tvk_dealloc(void *ptr, size_t alignment);

TVK_API tvk_allocator tvk_default_allocator(void);
TVK_API void *tvk_allocator_alloc(const tvk_allocator *allocator, size_t size,
                                  size_t alignment);
TVK_API void *tvk_allocator_realloc(const tvk_allocator *allocator, void *ptr,
                                    size_t old_size, size_t new_size,
                                    size_t alignment);
TVK_API void tvk_allocator_free(const tvk_allocator *allocator, void *ptr,
                                size_t size, size_t alignment);

TVK_API tvk_strview tvk_strview_from_cstr(const char *cstr);
TVK_API tvk_strview tvk_strview_from_bytes(const uint8_t *data, size_t length);
TVK_API tvk_status tvk_strview_slice(tvk_strview view, size_t offset,
                                     size_t length, tvk_strview *out);
TVK_API tvk_status tvk_strview_concat(tvk_strview left, tvk_strview right,
                                      uint8_t *destination,
                                      size_t destination_capacity,
                                      tvk_strview *out);
TVK_API int tvk_strview_equal(tvk_strview left, tvk_strview right);
TVK_API int tvk_strview_compare(tvk_strview left, tvk_strview right);
TVK_API uint64_t tvk_strview_hash(tvk_strview view);
TVK_API int tvk_strview_utf8_valid(tvk_strview view);
TVK_API tvk_status tvk_strview_utf8_codepoint_count(tvk_strview view,
                                                    size_t *out_count);

TVK_API int tvk_buffer_reserve(tvk_buffer *buffer, size_t capacity);
TVK_API tvk_status tvk_buffer_append(tvk_buffer *buffer, const uint8_t *data,
                                     size_t length);
TVK_API tvk_status tvk_buffer_append_byte(tvk_buffer *buffer, uint8_t byte);
TVK_API void tvk_buffer_clear(tvk_buffer *buffer);
TVK_API void tvk_buffer_reset(tvk_buffer *buffer);
TVK_API void tvk_buffer_destroy(tvk_buffer *buffer);
TVK_API tvk_strview tvk_buffer_as_strview(const tvk_buffer *buffer);

#ifdef __cplusplus
}
#endif
#endif
