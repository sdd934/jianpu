[app]

# 简谱编辑器
title = Jianpu Editor
package.name = jianpu
package.domain = org.example.jianpu

source.dir = .
source.include_exts = py,png,jpg,kv,atlas

version = 0.1

requirements = python3,kivy,numpy

orientation = portrait
fullscreen = 0

# Android SDK/NDK (按本机实际路径修改)
# android.sdk_path = /path/to/android-sdk
# android.ndk_path = /path/to/android-ndk

[buildozer]
log_level = 2
warn_on_root = 1
