UV ?= uv
CC ?= clang
.PHONY: sync test examples runtime test-runtime clean
sync:
	$(UV) sync --locked
test:
	$(UV) run python -m unittest discover -s tests -v
examples:
	$(UV) run python -m tavik check examples/hello.tvk
	$(UV) run python -m tavik run examples/hello.tvk
	$(UV) run python -m tavik run examples/hello.tvk --engine vm
	$(UV) run python -m tavik build examples/hello.tvk -o build/hello
	./build/hello
	$(UV) run python -m tavik run examples/fibonacci.tvk
	$(UV) run python -m tavik run examples/fibonacci.tvk --engine vm
	$(UV) run python -m tavik run examples/contracts.tvk
	$(UV) run python -m tavik build examples/game_loop.tvk -o build/game_loop
	./build/game_loop
	$(UV) run python -m tavik check examples/enums_result.tvk
	$(UV) run python -m tavik run examples/enums_result.tvk
	$(UV) run python -m tavik build examples/enums_result.tvk -o build/enums_result
	./build/enums_result
	$(UV) run python -m tavik check examples/features_0_3.tvk
	$(UV) run python -m tavik run examples/features_0_3.tvk
	$(UV) run python -m tavik build examples/features_0_3.tvk -o build/features_0_3
	./build/features_0_3
	$(UV) run python -m tavik check examples/modules/main.tvk
	$(UV) run python -m tavik run examples/modules/main.tvk
	$(UV) run python -m tavik build examples/modules/main.tvk -o build/modules
	./build/modules
runtime:
	mkdir -p build
	$(CC) -std=c11 -Wall -Wextra -Werror -O2 -Iruntime -c runtime/tavik_runtime.c -o build/tavik_runtime.o
	ar rcs build/libtavik_runtime.a build/tavik_runtime.o
clean:
	rm -rf build .venv .pytest_cache __pycache__ tavik_lang.egg-info

.PHONY: test-runtime
test-runtime: runtime
	$(CC) -std=c11 -Wall -Wextra -Werror -Iruntime tests/test_runtime.c runtime/tavik_runtime.c -o build/test_runtime
	./build/test_runtime
