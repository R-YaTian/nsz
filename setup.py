from cx_Freeze import setup, Executable

# Dependencies are automatically detected, but it might need fine tuning.
build_exe_options = {
    "packages": ["kivy"],
    "excludes": ["tkinter",
                 "_remote_debugging",
                 "wheel",
                 "setuptools",
                 "packaging"]
}

executables = [
    Executable("nsz.py",
               target_name='nsz',
               icon='nsz/nsZip.ico',
               copyright="Copyright (C) 2026 Nico Bosshard",
               shortcut_name="nsz",
               shortcut_dir= "ProgramMenuFolder")
]

setup(
    name="nsz",
    version="4.6.1",
    description="NSZ (Nintendo Switch Zip) and XCZ (compressed XCI) compressor/decompressor",
    options={"build_exe": build_exe_options},
    executables=executables
)
