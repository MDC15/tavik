# Tavik — ngôn ngữ lập trình native

Tavik là dự án ngôn ngữ lập trình độc lập, có kiểu tĩnh, hướng tới ứng dụng
native, hệ thống và game. Bản 0.2.0 alpha hạ cú pháp bề mặt `.tvk` qua frontend
thành MIR có CFG và kiểu, rồi sinh trực tiếp LLVM IR bằng `llvmlite`; LLVM
verifier kiểm tra module trước khi Clang tối ưu và liên kết thành executable.
Native AOT là đường thực thi mặc định. Interpreter cây AST là công cụ tham
chiếu/kiểm thử; stack bytecode VM là tùy chọn cho tập con scalar và chưa ổn định.

**Đây là bản compiler foundation có thể chạy và kiểm thử, chưa phải Tavik 1.0
production-ready.** Những phần đã triển khai, đang làm dở và chưa triển khai
được ghi rõ tại [`docs/status.md`](docs/status.md); API kế hoạch không được
quảng cáo như API đã hoạt động.

## Cài đặt

Yêu cầu Python 3.11+, `uv` và Clang 15+ (Clang 17+ đã kiểm thử). `llvmlite` được
ghim trong `uv.lock` và cài bằng `uv sync --locked`.

```bash
uv venv
uv sync --locked
uv run tavik --version
uv run tavik doctor
```

Chạy thử, xem MIR/LLVM IR và build executable native:

```bash
uv run tavik check examples/hello.tvk
uv run tavik run examples/hello.tvk
uv run tavik run examples/hello.tvk --engine vm
uv run tavik emit mir examples/hello.tvk
uv run tavik emit llvm examples/hello.tvk -o build/hello.ll
uv run tavik build examples/hello.tvk -o build/hello
./build/hello
```

Cài CLI dùng toàn hệ thống từ checkout local:

```bash
uv tool install --from /path/to/tavik tavik-lang
```

Sau khi `~/.local/bin` (Linux/macOS) hoặc thư mục executable tương ứng của uv
được thêm vào `PATH`, có thể chạy `tavik` trong các thư mục dự án khác.

## Tạo project và chạy test ngôn ngữ

```bash
uv run tavik new my-app --path my-app
cd my-app
tavik pkg tree
tavik build
./build/my-app

# Chạy các hàm `fn test_*()` bằng interpreter tham chiếu
uv run tavik test tests/language_test.tvk
uv run tavik test tests/language_test.tvk --format json
```

## Cú pháp ví dụ

```tavik
import std::io

struct Player {
    name: String,
    health: i32,
}

fn update(x: f64, velocity: f64, dt: f64) -> f64 !{} {
    return x + velocity * dt
}

fn main() -> Unit !{io} {
    var position: f64 = 0.0
    position = update(position, 12.0, 1.0 / 60.0)
    let player = Player(name: "hero", health: 100)
    io::println(player.health)
    io::println(position)
}
```

Tập con chạy được hiện tại gồm scalar (`i32`/`i64`/integer, `f64`/float, `bool`,
`Unit`), chuỗi, `struct`/`shape` với value semantics và field invariant, hàm,
`let`/`var`, gán, biểu thức, `if/else`, `while`, `return`, `assert`,
`print`/`println` (qua `std::io`), `min`/`max`/`abs`/`len`. Backend LLVM chấp
nhận scalar và struct theo giá trị; tham số borrow (`&T`/`&mut T`), `Option`/
`if let`, hàm fallible, deadline và stdlib chưa hỗ trợ bị từ chối bằng
diagnostic rõ ràng thay vì âm thầm biên dịch sai.

## Kiến trúc và giới hạn

- **Native AOT mặc định**: `Tavik -> kiểm tra -> MIR CFG -> LLVM IR ->
  LLVM verifier -> Clang/LLVM -> executable`. `--backend c` giữ đường hạ C
  bootstrap cũ để so sánh tương thích.
- **Ownership/borrow checker**: phân tích dataflow trên CFG cho move/borrow/
  escape/partial-move/loop/branch; chưa có lifetime inference đầy đủ hay kiểm
  tra liên thủ tục.
- **Chưa có**: borrow parameter trong backend native, `Option`/`if let`/`try`
  hạ native, generics/traits/enums, async runtime, package registry/dependency
  resolver, LSP/debugger production, đầy đủ standard library, UI/GPU adapter đa
  nền tảng, stable ABI.
- **C runtime** (`runtime/`) là thư viện C11 build riêng (allocator, UTF-8 view,
  hash, buffer); hiện chưa được link tự động vào executable do compiler sinh.

Không nên dùng Tavik 0.2 để xây dựng sản phẩm yêu cầu an toàn bộ nhớ hoặc ABI ổn
định trước khi các cổng 1.0 được hoàn thành.

## Kiểm thử

```bash
uv run python -m unittest discover -s tests -v
uv run python -m tavik test tests/language_test.tvk
make examples
make test-runtime
uv build
```
