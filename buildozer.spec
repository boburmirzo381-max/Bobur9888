[app]
title = Элмар: Осада
package.name = elmarsiege
package.domain = org.elmar
source.dir = .
source.include_exts = py
version = 1.0
requirements = python3,pygame
orientation = landscape
fullscreen = 1

# Android 7.0 = API 24
android.minapi = 24
android.api = 33
android.archs = arm64-v8a, armeabi-v7a
android.accept_sdk_license = True
android.permissions =
p4a.bootstrap = sdl2

[buildozer]
log_level = 2
warn_on_root = 1
