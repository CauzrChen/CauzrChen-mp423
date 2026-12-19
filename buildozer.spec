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
android.build_tools = 35.0.0
android.skip_update = True

[buildozer]
log_level = 2

[app:android]
android.api = 33
android.minapi = 21
android.ndk = 25b
android.archs = arm64-v8a
android.permissions = READ_EXTERNAL_STORAGE,WRITE_EXTERNAL_STORAGE,MANAGE_EXTERNAL_STORAGE
android.allow_backup = False
android.accept_sdk_license = True
