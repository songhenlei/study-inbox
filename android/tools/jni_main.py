"""Run one JDK tool using the JNI Invocation API on Windows x64.

Used only with --jni when Windows cannot initialize the standalone Java launcher.
The stable function-table indices are defined in JAVA_HOME/include/jni.h.
"""
import ctypes as c
import os
from pathlib import Path
import sys

Ptr = c.c_void_p


class Option(c.Structure):
    _fields_ = [("optionString", c.c_char_p), ("extraInfo", Ptr)]


class InitArgs(c.Structure):
    _fields_ = [("version", c.c_int), ("nOptions", c.c_int),
                ("options", c.POINTER(Option)), ("ignoreUnrecognized", c.c_ubyte)]


def method(handle, index, result, *args):
    table = c.cast(handle, c.POINTER(c.POINTER(Ptr)))[0]
    return c.WINFUNCTYPE(result, Ptr, *args)(table[index])


def main(classpath, name, *args):
    jdk = Path(os.environ["JAVA_HOME"]) / "bin"
    with os.add_dll_directory(str(jdk)):
        jvm = c.WinDLL(str(jdk / "server/jvm.dll"))
        opts = (Option * 3)(Option(b"-Djava.awt.headless=true"), Option(b"-Xmx1536m"),
                            Option(("-Djava.class.path=" + classpath).encode("mbcs")))
        init = InitArgs(0x00010008, len(opts), opts, 0)
        vm, env = Ptr(), Ptr()
        if jvm.JNI_CreateJavaVM(c.byref(vm), c.byref(env), c.byref(init)):
            raise SystemExit("Cannot start JVM")
        try:
            find = method(env, 6, Ptr, c.c_char_p)  # FindClass
            main_class = find(env, name.replace(".", "/").encode("ascii"))
            if not main_class:
                raise RuntimeError("Missing " + name)
            get_static = method(env, 113, Ptr, Ptr, c.c_char_p, c.c_char_p)
            entry = get_static(env, main_class, b"main", b"([Ljava/lang/String;)V")
            if not entry:
                raise RuntimeError("Missing main method")
            new_array = method(env, 172, Ptr, c.c_int, Ptr, Ptr)
            new_string = method(env, 163, Ptr, c.c_wchar_p, c.c_int)  # NewString (UTF-16)
            set_at = method(env, 174, None, Ptr, c.c_int, Ptr)
            argv = new_array(env, len(args), find(env, b"java/lang/String"), None)
            for i, arg in enumerate(args):
                set_at(env, argv, i, new_string(env, arg, len(arg.encode("utf-16-le")) // 2))
            # CallStaticVoidMethodA with a single jvalue holding the String[] reference.
            method(env, 143, None, Ptr, Ptr, Ptr)(env, main_class, entry, c.byref(Ptr(argv)))
            if method(env, 15, Ptr)(env):  # ExceptionOccurred
                method(env, 16, None)(env)  # ExceptionDescribe
                raise SystemExit(1)
        finally:
            method(vm, 3, c.c_int)(vm)  # DestroyJavaVM


if __name__ == "__main__":
    main(*sys.argv[1:])
