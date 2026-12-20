// Nova's own process for its Python code, so macOS shows "Nova" and not "Python" in the Dock, the app switcher,
// Force Quit and Activity Monitor.
//
// A framework Python (Homebrew, python.org) runs inside its own Python.app, and macOS lists every process that
// draws a window or reads the screen as an app called "Python", with a Dock icon. This program is the executable
// of Nova.app/Contents/Helpers/NovaCore.app (LSUIElement: no Dock icon). It loads the same Python library the
// virtual environment uses and runs it in this process, so `NovaCore script.py` behaves like `python script.py`.
//
// NOVA_PYTHON names the virtual environment's python (the launcher sets it). When its library cannot be loaded,
// that python runs instead: Nova always starts.
#include <dlfcn.h>
#include <libgen.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

typedef int (*python_main)(int, char **);

static python_main find_main(const char *python) {
    char real[PATH_MAX], copy[PATH_MAX], lib[PATH_MAX];
    if (!realpath(python, real)) return NULL;                 // .../Versions/3.12/bin/python3.12
    strlcpy(copy, real, sizeof copy);
    const char *name = strrchr(real, '/') + 1;
    const char *bin = dirname(copy);
    const char *forms[] = {"%s/../Python", "%s/../lib/lib%s.dylib"};     // a framework; any other build
    for (int i = 0; i < 2; i++) {
        snprintf(lib, sizeof lib, forms[i], bin, name);
        void *h = access(lib, R_OK) == 0 ? dlopen(lib, RTLD_NOW | RTLD_GLOBAL) : NULL;
        python_main run = h ? (python_main)dlsym(h, "Py_BytesMain") : NULL;
        if (run) return run;
    }
    return NULL;
}

int main(int argc, char **argv) {
    char *python = getenv("NOVA_PYTHON");
    if (!python || !*python) {
        fprintf(stderr, "NovaCore: NOVA_PYTHON is not set (Nova.app starts this program)\n");
        return 64;
    }
    argv[0] = python;                                         // Python finds its virtual environment from this
    python_main run = find_main(python);
    if (run) return run(argc, argv);
    const char *why = dlerror();
    fprintf(stderr, "NovaCore: running %s itself (%s)\n", python, why ? why : "no Python library found");
    execv(python, argv);
    perror("NovaCore");
    return 127;
}
