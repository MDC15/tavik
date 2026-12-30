# C runtime API

`runtime/tavik_runtime.h` is a standalone, C11-compatible C ABI with C++
`extern "C"` guards. It contains no pthread, GUI, or graphics dependencies.
Build and verify it with `make runtime` and `make test-runtime` (warning-clean
under `-std=c11 -Wall -Wextra -Werror`).

The compiler does not automatically link this library in 0.1; consumers must
link `build/libtavik_runtime.a` explicitly.

## Status and panic

- `tvk_status`: `TVK_OK`, `TVK_ERR_INVALID_ARGUMENT`, `TVK_ERR_OUT_OF_MEMORY`,
  `TVK_ERR_OVERFLOW`, `TVK_ERR_OUT_OF_BOUNDS`, `TVK_ERR_INVALID_UTF8`.
- `tvk_status_name(status)`: returns the enum name as a static string, or
  `"TVK_UNKNOWN"` for unrecognized values.
- `tvk_panic(message, file, line)`: prints
  `Tavik panic at <file>:<line>: <message>` to stderr (substituting
  `<unknown>` / `unspecified failure` for null inputs) and aborts.

## Allocation and allocators

- `tvk_alloc(size, alignment)` / `tvk_dealloc(ptr, alignment)`: legacy aligned
  allocation using the default libc backend. `alignment` must be `0` or a power
  of two; alignments below `sizeof(void *)` are rounded up to `sizeof(void *)`.
  `size == 0` allocates one byte. Returns `NULL` on invalid alignment or
  allocation failure. `tvk_dealloc(NULL, ...)` is a no-op.
- `tvk_allocator`: optional allocator interface with `alloc`, `realloc`, and
  `free` callbacks plus an opaque `user_data` pointer:
  - `alloc(user_data, size, alignment)`
  - `realloc(user_data, ptr, old_size, new_size, alignment)`
  - `free(user_data, ptr, size, alignment)`
- `tvk_default_allocator()`: returns a `tvk_allocator` backed by libc.
- `tvk_allocator_alloc(allocator, size, alignment)`,
  `tvk_allocator_realloc(allocator, ptr, old_size, new_size, alignment)`, and
  `tvk_allocator_free(allocator, ptr, size, alignment)`: thin validated
  wrappers. Passing a `NULL` allocator selects the default allocator.
- Wrapper behavior: alignments are validated and normalized before callbacks
  run; zero sizes are normalized to `1` (including the `size` passed to
  `free`). Invalid alignment returns `NULL` without invoking the callback.
  `realloc` with `ptr == NULL` dispatches to the allocator's `alloc` callback;
  `free` with `ptr == NULL` is a no-op. Missing required callbacks return
  `NULL` for allocation/reallocation and make `free` a no-op. Callback failure
  returns `NULL`; a failed reallocation must leave the original allocation
  unchanged.

## Byte string views

`tvk_strview` is a non-owning `{const uint8_t *data; size_t length;}` view that
may contain embedded NUL bytes. A non-zero length requires non-null `data`.

- `tvk_strview_from_cstr(cstr)`: builds a view from a NUL-terminated string;
  `NULL` returns an empty view.
- `tvk_strview_from_bytes(data, length)`: builds a view over raw bytes;
  `NULL` data returns an empty view.
- `tvk_strview_equal(left, right)`: byte equality.
- `tvk_strview_compare(left, right)`: unsigned-byte lexicographic comparison,
  returning `-1`, `0`, or `1`.
- `tvk_strview_hash(view)`: deterministic 64-bit FNV-1a hash.
- `tvk_strview_slice(view, offset, length, out)`: writes a subview to `out`.
  Returns `TVK_ERR_OUT_OF_BOUNDS` if the range does not fit, without modifying
  `out`. Zero-length slices at `offset == view.length` are valid.
- `tvk_strview_concat(left, right, destination, destination_capacity, out)`:
  copies both views into caller-owned `destination` (inputs must not alias the
  destination). Returns `TVK_ERR_OVERFLOW` on length overflow,
  `TVK_ERR_OUT_OF_BOUNDS` when capacity is insufficient, and
  `TVK_ERR_INVALID_ARGUMENT` for null/broken arguments; `out` is only written
  on success.
- `tvk_strview_utf8_valid(view)`: validates UTF-8 (rejects overlong forms,
  UTF-16 surrogates, values above U+10FFFF, truncated sequences, and invalid
  continuation bytes).
- `tvk_strview_utf8_codepoint_count(view, out_count)`: validates and returns
  the Unicode scalar count. Returns `TVK_ERR_INVALID_UTF8` on invalid input or
  `TVK_ERR_INVALID_ARGUMENT` for a null output/broken non-empty view; `out_count`
  is only written on success.

## Growable byte buffers

`tvk_buffer` owns `{uint8_t *data; size_t length; size_t capacity;}` allocated
with the default allocator. Zero-initialization `{0}` produces an empty buffer.

- `tvk_buffer_reserve(buffer, capacity)`: legacy `int` API returning `1` on
  success and `0` on failure. Growth is geometric and overflow-checked; a
  failed reallocation leaves `data`, `length`, and `capacity` untouched.
- `tvk_buffer_append(buffer, data, length)`: appends bytes, returning `TVK_OK`,
  `TVK_ERR_INVALID_ARGUMENT`, `TVK_ERR_OVERFLOW`, or `TVK_ERR_OUT_OF_MEMORY`.
  Appending zero bytes is a successful no-op. On failure the buffer and its
  existing contents are preserved.
- `tvk_buffer_append_byte(buffer, byte)`: appends one byte with the same status
  and preservation guarantees.
- `tvk_buffer_clear(buffer)`: sets `length` to `0`, retaining `data` and
  `capacity`.
- `tvk_buffer_reset(buffer)`: frees `data` and zeros the struct.
- `tvk_buffer_destroy(buffer)`: releases the buffer (same behavior as reset).
- `tvk_buffer_as_strview(buffer)`: returns a view over the current contents.
- Clear/reset/destroy are null-safe.
