# API và CLI Tavik 0.2

## CLI

| Lệnh | Tác dụng |
|---|---|
| `tavik check [FILE] [--format text\|json] [--json]` | Parse và kiểm tra kiểu/effect/ownership; bỏ FILE thì đọc entry trong `tavik.toml` |
| `tavik run FILE [--engine interpreter\|vm]` | Chạy AST interpreter hoặc stack bytecode VM tùy chọn |
| `tavik build [FILE] -o APP [--backend llvm\|c]` | AOT build executable native; mặc định LLVM trực tiếp, `c` là đường bootstrap cũ |
| `tavik build` | Build entry point trong `tavik.toml` |
| `tavik emit mir FILE [-o FILE]` | Xuất typed CFG MIR xác định (deterministic) |
| `tavik emit llvm FILE [-o FILE.ll]` | Xuất LLVM IR trực tiếp từ MIR |
| `tavik emit-llvm FILE -o FILE.ll` | Alias cũ của `emit llvm` |
| `tavik test [FILE...] [--format text\|json]` | Chạy các hàm `fn test_*()` bằng interpreter; mặc định tìm `tests/**/*.tvk` |
| `tavik lint FILE [--format text\|json]` | Kiểm tra cộng cảnh báo vệ sinh source |
| `tavik explain CODE` | Giải thích mã diagnostic |
| `tavik fmt FILE [--check]` | Xóa trailing whitespace, bảo đảm newline cuối file |
| `tavik init NAME` / `tavik new NAME` | Tạo project mới |
| `tavik clean [--root DIR]` | Xóa `build/` và `.tavik/` |
| `tavik pkg tree` | Xem dependency khai báo trong manifest |
| `tavik doctor` | Kiểm tra `uv`, Clang và `llvmlite` |

## C runtime

Header công khai: [`runtime/tavik_runtime.h`](../runtime/tavik_runtime.h).

- `tvk_panic(message, file, line)`: ghi thông báo và abort.
- `tvk_alloc(size, alignment)`, `tvk_realloc`, `tvk_dealloc`: cấp phát aligned
  với allocator mặc định.
- `tvk_allocator`, các API `*_with_allocator`: allocator interface tùy biến.
- `tvk_strview_*`: byte string view, slice, concat, compare, hash FNV-1a,
  UTF-8 validation/codepoint count.
- `tvk_buffer_*`: growable byte buffer với reserve/append/clear/reset.

Build và test thư viện:

```bash
make runtime
make test-runtime
```

Lưu ý: C runtime hiện build riêng, compiler chưa tự link vào từng ứng dụng.
Bytecode VM chỉ hỗ trợ tập con scalar; định dạng bytecode là riêng tư và chưa
ổn định. Chưa có `pkg add`/`pkg update`, resolver, `doc`, hay LSP.
