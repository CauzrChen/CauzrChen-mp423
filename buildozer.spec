[app]
title = mp4to3gp
package.name = mp4to3gp
package.domain = org.example
version = 0.1
source.dir = .
source.include_exts = py,png,jpg,kv,atlas,json
requirements = python3,kivy,android,ffmpeg
orientation = portrait
fullscreen = 0

android.api = 33
android.minapi = 21
android.ndk = 25b
android.build_tools_version = 33.0.2
android.skip_update = True
android.accept_sdk_license = True
android.archs = arm64-v8a
android.permissions = READ_EXTERNAL_STORAGE,WRITE_EXTERNAL_STORAGE,MANAGE_EXTERNAL_STORAGE
android.allow_backup = False

[buildozer]
log_level = 2
warn_on_root = 0
