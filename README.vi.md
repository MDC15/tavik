# Tavik

Tavik là ngôn ngữ có kiểu tĩnh với toolchain biên dịch native AOT. Mã nguồn
`.tvk` được hạ qua MIR dạng CFG có kiểu, sinh trực tiếp LLVM IR, kiểm tra bằng
LLVM verifier, rồi để Clang tối ưu và liên kết thành executable native.

> **Trạng thái: 0.2.0-alpha.** Đây là nền tảng compiler có thể chạy và kiểm thử,
> chưa phải ngôn ngữ production-ready. Tập tính năng hỗ trợ, giới hạn và phần
> chưa triển khai được ghi tại [`docs/status.md`](docs/status.md).

## Yêu cầu

- Python 3.11+
- `uv`
- Clang 15+ (đã kiểm thử với Clang 17+)

`llvmlite` được ghim trong `uv.lock` và cài bằng `uv sync --locked`.

## Bắt đầu nhanh

```sh
uv sync --locked
uv run tavik --version
uv run tavik doctor

uv run tavik check examples/hello.tvk
uv run tavik run examples/hello.tvk
uv run tavik run examples/hello.tvk --engine vm
uv run tavik emit mir examples/hello.tvk
uv run tavik emit llvm examples/hello.tvk -o build/hello.ll
uv run tavik build examples/hello.tvk -o build/hello
./build/hello
```

Tạo và build một project:

```sh
uv tool install --from . tavik-lang   # tùy chọn: cài CLI `tavik` toàn hệ thống

tavik new my-app --path my-app
cd my-app
tavik pkg tree
tavik build
./build/my-app
```

Chạy các hàm `fn test_*()` bằng interpreter tham chiếu:

```sh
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

Tập chạy được hiện tại gồm scalar (`i32`/`i64`/integer, `f64`/float, `bool`,
`Unit`), chuỗi, `struct`/`shape` theo value semantics với field invariant, hàm có
kiểu tham số/trả về và effect set rõ ràng, `let`/`var`, gán, biểu thức,
`if`/`else`, `while`, `return`, `assert`, hợp đồng `requires`/`ensures`, và
builtin `print`/`io::println`, `min`, `max`, `abs`, `len`.

Đường LLVM native từ chối rõ ràng tham số borrow (`&T`/`&mut T`),
`Option`/`if let`, hàm fallible, deadline và lời gọi stdlib chưa hỗ trợ thay vì
âm thầm biên dịch sai.

## Cấu trúc dự án

- `tavik/` — CLI, frontend adapter, MIR CFG có kiểu, backend LLVM, compiler
  driver, project manifest, stack VM tùy chọn.
- `tavik/_core/` — lõi bootstrap vendored (MIT): parser, checker, interpreter,
  ownership primitives và đường hạ C cũ.
- `runtime/` — thư viện primitive C11 độc lập và test.
- `stdlib/` — ranh giới mã nguồn standard library.
- `docs/` — tài liệu ngôn ngữ, backend, API, nền tảng, ABI và trạng thái.
- `examples/` — ví dụ được chạy trong CI.
- `rfcs/` — quy trình phát triển ngôn ngữ và các quyết định thiết kế.

## Backend và tính khả chuyển

Native AOT là đường mặc định:

`Tavik source -> bootstrap AST/checks -> typed CFG MIR -> LLVM IR -> LLVM verifier -> Clang optimize/link -> executable`

`--backend c` chọn đường hạ C cũ để kiểm tra tương thích và đối chiếu. LLVM chỉ
là phụ thuộc lúc build; executable tạo ra không cần thư viện LLVM. `--target`
được chuyển tiếp cho linker/toolchain đã cài và không được xem là hỗ trợ
cross-platform đã kiểm chứng.

Đồ họa, cửa sổ, âm thanh và nhập liệu là package nền tảng, không phải cú pháp
ngôn ngữ; compiler và runtime lõi không phụ thuộc thư viện đa phương tiện.

## Phát triển

```sh
uv run python -m unittest discover -s tests -v
uv run python -m unittest tests.test_mir_llvm -v
uv run python -m tavik test tests/language_test.tvk
python -m compileall -q tavik tests
make test
make examples
make test-runtime
```

CI chạy bộ `unittest`, `make examples` và `make test-runtime` trên Linux.

## Phiên bản

Trước 1.0, ngôn ngữ và manifest có thể thay đổi phá vỡ tương thích. Mã chẩn đoán
và định dạng nguồn được đánh phiên bản; ABI chưa ổn định ở 0.2. Package dùng
semantic versioning và commit `uv.lock`.

## Giấy phép

Mã Tavik mới dùng Apache-2.0. Phần bootstrap vendored trong `tavik/_core/` có
nguồn gốc từ Phach và giữ giấy phép MIT; xem `NOTICE` và
`LICENSES/MIT-phach-bootstrap.txt`.
