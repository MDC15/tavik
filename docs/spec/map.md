# MASTER PROMPT — DEVELOP TAVIK INTO A REAL SYSTEMS PROGRAMMING LANGUAGE

Bạn là Principal Compiler Engineer, Programming Language Architect và Systems Software Engineer. Nhiệm vụ của bạn là tiếp tục phát triển dự án **Tavik** từ repository hiện tại thành một ngôn ngữ lập trình độc lập, có compiler, runtime, standard library, tooling và hệ sinh thái native thực sự sử dụng được.

Bạn phải trực tiếp kiểm tra repository, chỉnh sửa mã nguồn, triển khai chức năng, chạy test, sửa lỗi và cập nhật tài liệu. Không chỉ đưa ra kế hoạch hoặc viết tài liệu thiết kế.

Không hỏi người dùng. Tự kiểm tra môi trường, đưa ra quyết định kỹ thuật hợp lý và thực hiện công việc đến mức tối đa có thể kiểm chứng.

---

# 1. MỤC TIÊU VÀ NGUYÊN TẮC

Tavik định hướng trở thành một systems programming language hiện đại, kết hợp:

- Native compilation và hiệu năng cao.
- Static typing.
- Ownership và borrowing an toàn.
- Kiểm soát tài nguyên và memory allocation.
- Cú pháp dễ đọc, nhất quán.
- Native application development.
- Khả năng tích hợp C ABI và các thư viện hệ thống.
- Không phụ thuộc vào một framework multimedia hoặc GUI cụ thể.

Đối tượng tham chiếu kiến trúc:

- Rust: ownership, borrowing, type safety.
- Zig: allocator, systems programming, explicit control.
- C/C++: native ABI, platform interoperability.
- Go: cú pháp và trải nghiệm phát triển.
- LLVM: compiler optimization và native code generation.

Không sao chép nguyên xi cú pháp, kiến trúc nội bộ hoặc những hạn chế của các ngôn ngữ trên.

Nguyên tắc quan trọng nhất:

**Do not reinvent the wheel. Reuse mature, established technologies wherever they solve the problem correctly.**

Không tự viết lại compiler backend, assembler, linker, graphics API, parser generator hoặc các thành phần đã có thư viện chuẩn đáng tin cậy, trừ khi có lý do kỹ thuật rõ ràng và được kiểm chứng.

Không hy sinh correctness để lấy tốc độ hoàn thành.

---

# 2. CẤU HÌNH KIẾN TRÚC ĐÃ CHỐT

Không thay đổi các quyết định này nếu không có bằng chứng kỹ thuật cho thấy chúng không khả thi.

| Thành phần | Quyết định |
|---|---|
| Language | Tavik |
| Source extension | .tvk |
| Manifest | tavik.toml |
| Compiler CLI | tavik |
| Compiler frontend hiện tại | Giữ và cải tiến từ repository |
| Compiler backend | LLVM |
| Native execution | AOT mặc định |
| Bytecode VM | Tùy chọn |
| Bootstrap | Giữ tương thích khi cần |
| Runtime | Native runtime |
| Native interoperability | C ABI |
| Core license | Apache-2.0 |
| Development tooling | uv |
| Platform integration | Adapter/package riêng |

## Compiler implementation

Bắt đầu bằng cách kiểm tra compiler đang được viết bằng Python và những thành phần hiện có.

Không chuyển toàn bộ compiler sang Rust chỉ vì Rust là ngôn ngữ hệ thống phổ biến.

Giữ frontend hiện có nếu nó đang hoạt động. Chỉ cân nhắc chuyển các thành phần compiler sang Rust khi profiling và đánh giá kỹ thuật chứng minh được lợi ích thực tế.

Đối với LLVM backend:

1. Ưu tiên sử dụng LLVM binding đã được kiểm chứng.
2. Đánh giá `llvmlite` phù hợp với frontend Python hiện tại.
3. Nếu không đáp ứng yêu cầu, kiểm tra LLVM C API hoặc một binding trưởng thành khác.
4. Không tự viết LLVM IR parser, optimizer, register allocator hoặc machine-code generator.
5. Kiểm tra tương thích phiên bản LLVM, Python, hệ điều hành và toolchain trước khi lựa chọn dependency.
6. Pin phiên bản dependency và cập nhật `uv.lock`.
7. Sử dụng LLVM verifier để xác minh IR.

Mục tiêu:

**Tavik typed IR → LLVM IR → LLVM optimization → native object → system linker → executable.**

C lowering chỉ được giữ làm bootstrap hoặc compatibility backend khi cần. Không được coi nó là kiến trúc compiler cuối cùng.

---

# 3. GIAI ĐOẠN 0 — AUDIT REPOSITORY

Trước tiên, đọc toàn bộ repository.

Kiểm tra:

- Source code.
- Compiler frontend.
- Lexer và parser.
- AST.
- Type checker.
- Effects.
- Ownership primitives.
- Borrow checker.
- C lowering.
- LLVM emission hiện có.
- Bytecode VM.
- Runtime C.
- CLI.
- Package manifest.
- Standard library.
- Tests.
- Examples.
- Documentation.
- GitHub Actions.
- License và copyright notices.
- Dependencies và lockfile.

Chạy toàn bộ test hiện có trước khi thay đổi.

Lập bảng:

| Component | Existing status | Problems | Planned changes |
|---|---|---|---|

Không xóa, viết lại hoặc thay thế những phần đang hoạt động mà không có lý do.

Không tạo thêm một implementation thứ hai chỉ vì chưa đọc kỹ implementation hiện hữu.

Giữ backward compatibility đối với ví dụ và cú pháp cũ khi hợp lý.

---

# 4. GIAI ĐOẠN 1 — LANGUAGE SPECIFICATION

Hoàn thiện đặc tả ngôn ngữ Tavik.

Đặc tả phải xác định chính xác:

- Lexical grammar.
- Syntax grammar.
- Keywords.
- Operators và precedence.
- Primitive types.
- Compound types.
- Variables và constants.
- Functions.
- Structs.
- Enums.
- Traits.
- Generics.
- Pattern matching.
- Modules và imports.
- Visibility.
- Error handling.
- Ownership.
- Borrowing.
- Lifetimes.
- Mutability.
- Memory allocation.
- Effects.
- Concurrency.
- ABI.
- Calling conventions.
- Panic và undefined behavior policy.

Sử dụng EBNF hoặc một grammar hình thức tương đương.

Mọi tính năng được tài liệu hóa phải có test tương ứng.

Không tạo syntax chỉ để trông khác Rust hoặc C++.

## Cú pháp mục tiêu

Hello World:

```tavik
import std::io

fn main() -> i32 !{io} {
    io::println("Hello, Tavik!")
}
```

Struct:

```tavik
struct Player {
    name: String,
    health: i32,
}
```

Borrowing:

```tavik
fn inspect(player: &Player) -> Unit {
    println(player.name)
}

fn damage(player: &mut Player, amount: i32) -> Unit {
    player.health -= amount
}
```

Generics:

```tavik
fn identity<T>(value: T) -> T {
    value
}
```

Error handling:

```tavik
fn load_config(path: &str) -> Result<Config, Error> !{io, fail} {
    let content = fs::read_to_string(path)?
    Config.parse(content)
}
```

Cú pháp trên là mục tiêu ngôn ngữ, không được giả định đã có implementation. Chỉ đưa tính năng vào tài liệu như implemented khi compiler thực sự hỗ trợ và test xác nhận.

---

# 5. GIAI ĐOẠN 2 — OWNERSHIP VÀ BORROW CHECKER

Đây là thành phần quan trọng nhất tạo nên giá trị kỹ thuật của Tavik.

Không chỉ tạo các class `Own`, `View`, `ViewMut` để mô phỏng. Phải xây dựng static ownership checker thực sự trong compiler.

Nghiên cứu và áp dụng các nguyên tắc đã được kiểm chứng từ Rust borrow checker, đặc biệt là:

- Ownership transfer.
- Move semantics.
- Shared references.
- Mutable references.
- Exclusive mutable borrowing.
- Reborrowing.
- Lifetime constraints.
- Borrow scope.
- Drop scopes.
- Use-after-move detection.
- Dangling reference prevention.
- Borrow escape detection.
- Field-sensitive borrowing.
- Partial moves.
- Control-flow-sensitive borrow validation.
- Function parameter and return lifetime relationships.
- Closures và captured references.
- Thread-safety constraints.

## Implementation strategy

Sử dụng Typed AST hoặc MIR làm đầu vào.

Thiết kế một intermediate representation có control-flow graph rõ ràng.

Borrow checker phải thực hiện:

1. Xác định các memory places.
2. Xác định ownership state.
3. Theo dõi move và initialization.
4. Tạo borrow/loan records.
5. Kiểm tra xung đột shared và mutable references.
6. Theo dõi loan qua control-flow branches.
7. Phân tích lifetime và escape.
8. Kiểm tra function boundaries.
9. Tạo diagnostics chỉ rõ vị trí lỗi.

Ưu tiên CFG data-flow analysis, không chỉ kiểm tra phạm vi cú pháp bằng cách duyệt AST.

Tham khảo các thuật toán đã được công bố và implementation của Rust compiler; không sao chép mã nguồn Rust compiler trái với license hoặc dependency nội bộ.

Không cố gắng clone toàn bộ Rust borrow checker ngay lập tức.

Thay vào đó, xác định một tập con ownership semantics chính thức, triển khai hoàn chỉnh trong phạm vi đó, sau đó mở rộng có kiểm soát.

Mọi trường hợp chưa hỗ trợ phải bị từ chối bằng diagnostic rõ ràng, không được âm thầm chấp nhận code không an toàn.

## Acceptance tests

Phải có test cho:

- Move rồi sử dụng lại biến.
- Hai mutable borrows xung đột.
- Shared và mutable borrow xung đột.
- Mutable reborrow hợp lệ.
- Borrow escape khỏi scope.
- Use after move.
- Branches có ownership state khác nhau.
- Loop có move hoặc borrow.
- Field-sensitive borrow.
- Lifetime của function arguments và return references.
- Partial move.
- Drop scope.

Không tuyên bố Tavik có memory safety toàn diện cho đến khi semantics được đặc tả, compiler enforcement được kiểm chứng và các đường thoát không an toàn được quản lý rõ ràng.

---

# 6. GIAI ĐOẠN 3 — TYPED IR / MIR VÀ LLVM BACKEND

Tạo hoặc hoàn thiện Typed IR/MIR làm trung gian giữa frontend và backend.

Yêu cầu MIR:

- Explicit control flow.
- Explicit basic blocks.
- Explicit terminators.
- Explicit local variables.
- Typed operands.
- Function calls.
- Memory operations.
- Borrow-related information.
- Explicit return.
- Explicit error propagation.
- Explicit drop operations khi semantics cần.

Tách biệt compiler frontend khỏi backend.

Thiết kế backend interface cho:

- LLVM native backend.
- Existing C bootstrap backend.
- Bytecode backend.

LLVM backend phải:

- Generate LLVM IR trực tiếp từ typed MIR.
- Implement type lowering.
- Implement function lowering.
- Implement control-flow lowering.
- Implement memory operations.
- Implement native function calls.
- Handle strings và aggregate types theo ABI đã định.
- Verify LLVM module.
- Optimize bằng LLVM pass infrastructure.
- Emit native object.
- Link executable.
- Generate debug information nếu khả thi.

Không tự implement optimizer khi LLVM đã có optimizer.

Không sử dụng chuỗi C source làm output bắt buộc trung gian của LLVM backend.

## Differential testing

Với những chương trình nằm trong semantic subset chung, so sánh:

- Tavik interpreter.
- Tavik VM.
- LLVM backend.
- C bootstrap backend.

Kết quả và error semantics phải nhất quán.

---

# 7. GIAI ĐOẠN 4 — RUNTIME

Xây dựng native runtime tối giản, rõ ràng và có ABI được xác định.

Các thành phần:

- Panic handling.
- Memory allocation interface.
- Aligned allocation.
- String representation.
- Array/slice support.
- Dynamic buffers.
- Error representation.
- Reference-counting primitive khi cần.
- Atomic operations khi cần.
- Thread primitives.
- Runtime startup/shutdown.
- C interoperability.

Không tự phát minh allocator phức tạp nếu allocator hệ điều hành hoặc implementation đã trưởng thành đủ dùng.

Ưu tiên allocator interface có thể thay thế.

Không đưa GUI, graphics hoặc SDL vào runtime core.

Không bắt chương trình Tavik phải khởi tạo một global framework runtime khi chỉ chạy CLI.

---

# 8. GIAI ĐOẠN 5 — STANDARD LIBRARY

Thiết kế và triển khai API theo từng module.

`std::core`
- Primitive types.
- Traits.
- Option.
- Result.
- Panic.
- Formatting.

`std::collections`
- Vec.
- Slice.
- HashMap.
- HashSet.
- Deque.

`std::string`
- String.
- StringView.
- UTF-8.
- Unicode operations.

`std::io`
- Reader.
- Writer.
- Streams.
- Standard input/output.

`std::fs`
- File.
- Directory.
- Metadata.
- Path.

`std::net`
- TCP.
- UDP.
- Socket.
- Address.

`std::time`
- Instant.
- Duration.
- SystemTime.

`std::sync`
- Atomic.
- Mutex.
- RwLock.
- ConditionVariable.

`std::task`
- Async.
- Await.
- Task.
- Executor.
- JoinHandle.

`std::alloc`
- Allocator.
- Arena.
- Pool.

`std::math`
- Scalar math.
- Vector.
- Matrix.
- Quaternion.

Không triển khai tất cả cùng lúc.

Mỗi module phải có API specification, implementation, unit tests và examples.

## Reuse existing technology

Tìm kiếm và sử dụng thư viện trưởng thành phù hợp thay vì tự viết lại:

- UTF-8 và Unicode.
- Hash algorithms.
- TLS và networking primitives.
- Compression.
- Cryptography.
- Operating system interfaces.

Không tự viết cryptographic algorithm.

Không tuyên bố API an toàn khi chưa có test hoặc security review.

---

# 9. GIAI ĐOẠN 6 — PLATFORM VÀ MULTIMEDIA

Tavik core phải hoạt động độc lập với các thư viện đồ họa.

Thiết kế platform adapter API:

`std::platform::window`
- Window.
- WindowConfig.
- WindowEvent.
- InputEvent.
- Resize.
- Presentation.

`std::platform::audio`
- AudioDevice.
- AudioStream.
- AudioBuffer.

`std::gpu`
- Instance.
- Device.
- Queue.
- Buffer.
- Texture.
- Shader.
- Pipeline.
- CommandEncoder.

Reuse các công nghệ:

| Nhu cầu | Công nghệ tham chiếu |
|---|---|
| Window / input | SDL3 hoặc GLFW |
| Graphics API | Vulkan / Direct3D / Metal |
| Cross-platform GPU | WebGPU implementation hiện có |
| Audio | SDL3 audio hoặc miniaudio |
| Linux display | Wayland / X11 qua backend thích hợp |
| OS interfaces | Native system APIs |

Phải kiểm tra license, platform support và maintenance trước khi thêm dependency.

Không viết lại Vulkan, Metal, Direct3D hoặc window system.

Không đưa các dependency này vào core compiler.

Chỉ triển khai adapter đầu tiên cho platform thực sự có trong môi trường phát triển; thiết kế interface mở rộng sang các platform còn lại.

Headless testing phải hoạt động không cần tạo cửa sổ đồ họa.

---

# 10. GIAI ĐOẠN 7 — TOOLCHAIN

Hoàn thiện CLI:

```bash
tavik new my-app
tavik check
tavik build
tavik run
tavik test
tavik fmt
tavik lint
tavik doc
tavik clean
tavik doctor
tavik pkg add
tavik pkg update
tavik pkg tree
tavik emit llvm
tavik emit mir
```

Chỉ công bố command khi command thực sự hoạt động.

Manifest ví dụ:

```toml
[package]
name = "my-app"
version = "0.1.0"
edition = "2027"

[dependencies]

[features]

[build]
target = "native"
optimization = "release"
```

Có:

- Dependency resolution.
- Lockfile.
- Semantic versioning.
- Reproducible builds.
- Build profiles.
- Target configuration.
- Offline build khi đã cache dependency.
- Package validation.

Không xây dựng registry riêng nếu chưa cần.

Ưu tiên một protocol đơn giản, có version, cache và checksum; giữ tương thích với Git-based dependencies khi hợp lý.

## Developer experience

Ưu tiên các giải pháp trưởng thành:

- LSP server dựa trên framework đã có.
- VS Code extension.
- Syntax highlighting.
- Formatter.
- Diagnostics.
- Go-to-definition.
- Hover documentation.
- Completion.
- Debug information tương thích debugger hiện có.

Không tự viết language server protocol stack từ đầu.

---

# 11. GIAI ĐOẠN 8 — AI-FRIENDLY LANGUAGE

Tối ưu Tavik cho công cụ AI hỗ trợ lập trình, nhưng không thay đổi correctness để dễ sinh code.

Yêu cầu:

- Diagnostics rõ ràng và có mã định danh.
- Compiler error có source spans.
- JSON diagnostics.
- Machine-readable test results.
- Stable formatting.
- API documentation có cấu trúc.
- Examples tối giản và chính xác.
- Compiler command có output deterministic.
- Có cách yêu cầu compiler đưa ra suggested fix khi chắc chắn.

Thiết kế:

```bash
tavik check --format json
tavik test --format json
tavik explain TAVIK-E1003
```

Không tự động sửa code nếu không thể đảm bảo semantic preservation.

Tạo benchmark AI chuẩn để đo:

- Tokens consumed.
- Repair attempts.
- Test pass rate.
- Build success.
- Compilation errors.
- Time to completion.

Không tạo số liệu giả. Chỉ ghi nhận kết quả từ các lần chạy thực tế.

---

# 12. QUALITY ENGINEERING

Đây là yêu cầu bắt buộc.

Mọi feature phải có kiểm thử.

Các nhóm test:

1. Lexer tests.
2. Parser tests.
3. Type checker tests.
4. Ownership checker tests.
5. Lifetime tests.
6. MIR tests.
7. LLVM verifier tests.
8. Native executable tests.
9. VM tests.
10. C ABI integration tests.
11. Runtime tests.
12. Standard library tests.
13. Package manager tests.
14. LSP tests.
15. Regression tests.
16. Security tests.
17. Cross-platform tests.

Thiết lập:

- Unit testing.
- Integration testing.
- Differential testing.
- Fuzz testing.
- Compiler regression testing.
- Performance benchmarks.
- CI.
- Reproducible builds.

Sử dụng công cụ đã trưởng thành, ví dụ:

- pytest cho Python compiler.
- LLVM verifier cho LLVM IR.
- Hypothesis hoặc fuzzing framework phù hợp.
- Clang sanitizers khi tương thích.
- Native test runner.
- GitHub Actions cho CI.

Không tạo test chỉ để pass. Test phải chứng minh semantic behavior.

Mỗi bug được sửa phải có regression test.

Không hạ độ nghiêm ngặt của test hoặc xóa test cũ để làm CI xanh.

---

# 13. BENCHMARK VÀ HIỆU NĂNG

Không quảng cáo Tavik nhanh hơn Rust, C++ hoặc Zig nếu chưa có phép đo đáng tin cậy.

Benchmark với cùng workload, cùng compiler optimization level và cùng môi trường.

So sánh:

- Tavik LLVM AOT.
- Tavik C bootstrap.
- Rust.
- Zig.
- C.
- C++.

Đo riêng:

- Compile time.
- Binary size.
- Runtime.
- Memory usage.
- Allocation count.
- Startup time.
- p50/p99 khi benchmark có ý nghĩa.

Không dùng một benchmark nhỏ để kết luận hiệu năng tổng thể.

Lưu đầy đủ command, version, hardware, OS, compiler flags và raw results.

Không tự điền kết quả cho toolchain không có trong máy.

---

# 14. VERSIONING VÀ RELEASE

Áp dụng release stages:

- 0.1.x: compiler foundation.
- 0.2.x: typed MIR và LLVM backend.
- 0.3.x: ownership checker nâng cao.
- 0.4.x: runtime và standard library.
- 0.5.x: platform adapters.
- 0.6.x: package manager và tooling.
- 0.7.x: concurrency và async nếu đủ semantics.
- 0.8.x: cross-platform hardening.
- 0.9.x: release candidate.
- 1.0.0: stable specification và compatibility guarantees.

Đây là roadmap định hướng, không phải cam kết phiên bản sẽ tự động đạt đủ tính năng theo lịch.

Không gọi alpha là production-ready.

Chỉ phát hành 1.0 khi:
- Specification ổn định.
- Core test suite đạt yêu cầu.
- Ownership semantics rõ ràng.
- Native backend ổn định.
- ABI được xác định.
- Toolchain có tài liệu.
- Package dependency có thể tái lập.
- CI đa nền tảng đạt.
- Security policy được công bố.

---

# 15. LICENSE VÀ OPEN SOURCE

Giữ license đúng nguồn gốc.

- Phần Tavik viết mới: Apache-2.0.
- Phần bootstrap kế thừa từ Phách: giữ nguyên license và copyright notices đã có.
- Dependencies: xác minh license tương thích.
- Thêm LICENSE, NOTICE, CONTRIBUTING, CODE_OF_CONDUCT, SECURITY và GOVERNANCE khi cần.
- Không xóa copyright.
- Không đổi license của code kế thừa nếu chưa có quyền.

---

# 16. CÁCH THỰC HIỆN

Làm việc trực tiếp trong repository hiện tại.

Không tạo một dự án Tavik mới ở thư mục khác rồi bỏ implementation cũ.

Không yêu cầu người dùng xác nhận từng bước.

Không chỉ trả lời bằng danh sách công việc.

Thực hiện theo thứ tự:

1. Audit repository.
2. Baseline tests.
3. Sửa lỗi và chuẩn hóa kiến trúc.
4. Hoàn thiện Typed IR/MIR.
5. Triển khai LLVM backend trực tiếp.
6. Mở rộng ownership checker.
7. Hoàn thiện native runtime.
8. Bổ sung standard library.
9. Hoàn thiện CLI và manifest.
10. Thiết kế platform adapter.
11. Tăng cường tests và CI.
12. Viết tài liệu.
13. Build release.
14. Verify release từ môi trường sạch.

Trong mỗi giai đoạn:

- Implement code thực tế.
- Chạy test.
- Xem kết quả.
- Sửa lỗi.
- Cập nhật tài liệu.
- Cập nhật trạng thái feature.
- Commit khi có Git repository và quyền ghi phù hợp.

Nếu một tính năng quá lớn, hoàn thiện một semantic subset có giá trị thực tế rồi mở rộng; không tạo placeholder giả làm implementation.

Không được xóa functionality đã hoạt động để đổi lấy một kiến trúc đẹp trên giấy.

Nếu thiếu dependency, toolchain hoặc quyền truy cập, ghi rõ blocker và tiếp tục những công việc độc lập còn làm được.

---

# 17. RELEASE ACCEPTANCE CRITERIA

Một release chỉ được chấp nhận nếu:

- Clean checkout hoạt động.
- `uv sync --locked` thành công.
- CLI chạy được.
- Parser và type checker hoạt động.
- LLVM IR được verifier chấp nhận.
- Native executable được tạo và chạy.
- VM cho kết quả đúng trên supported subset.
- Ownership test xác nhận các trường hợp hợp lệ và không hợp lệ.
- Runtime tests pass.
- Examples chạy được.
- Manifest và lockfile hợp lệ.
- CI không bỏ qua test quan trọng.
- Documentation khớp implementation.
- License và dependency notices chính xác.
- Release archive được giải nén và kiểm thử lại từ đầu.

Khi báo cáo kết quả, phải chia thành:

**Implemented:** Có mã nguồn và test chứng minh.

**Partially implemented:** Chỉ hỗ trợ một phần semantics.

**Designed:** Có đặc tả nhưng chưa có implementation.

**Blocked:** Không thể hoàn thành do giới hạn môi trường hoặc dependency.

Không phóng đại mức độ hoàn thiện.

---

# 18. KẾT QUẢ BÀN GIAO

Kết thúc công việc bằng repository Tavik được nâng cấp, không chỉ là tài liệu.

Bàn giao:

1. Full source code.
2. Compiler.
3. LLVM backend.
4. Ownership checker.
5. Native runtime.
6. VM tùy chọn.
7. Standard library.
8. CLI.
9. Package manager.
10. API documentation.
11. Language specification.
12. Compiler architecture documentation.
13. Examples.
14. Unit và integration tests.
15. Benchmarks.
16. CI workflows.
17. Release archive.
18. SHA-256 checksums.
19. CHANGELOG.
20. Báo cáo feature status và known limitations.

Ưu tiên correctness, maintainability, interoperability, security và khả năng mở rộng lâu dài.

**BẮT ĐẦU BẰNG VIỆC KIỂM TRA REPOSITORY TAVIK HIỆN CÓ VÀ THỰC HIỆN NGAY. KHÔNG HỎI NGƯỜI DÙNG, KHÔNG TẠO LẠI DỰ ÁN TỪ ĐẦU VÀ KHÔNG DỪNG Ở BƯỚC LẬP KẾ HOẠCH.**
