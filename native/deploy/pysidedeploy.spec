[app]

# Formal native application deployment. Paths are resolved from the repository
# root by native.build.build_standalone's isolated source mirror.
title = LoopNull Music
project_dir = ../..
input_file = native/standalone.py
exec_directory = dist/native/build/deploy-output
project_file =
icon = native/resources/icons/loopnull-music.ico

[python]

python_path =
packages = Nuitka==4.1.3,zstandard==0.25.0
android_packages = buildozer==1.5.0,cython==0.29.33

[qt]

# Data inclusion is explicit in Nuitka extra_args so pyside6-deploy does not
# copy adjacent Python package directories as loose source data.
qml_files =
excluded_qml_plugins = Qt3D,Qt5Compat,QtCharts,QtDataVisualization,QtGraphs,QtLocation,QtMultimedia,QtPositioning,QtQuick3D,QtRemoteObjects,QtScxml,QtSensors,QtTest,QtTextToSpeech,QtVirtualKeyboard,QtWebChannel,QtWebEngine,QtWebSockets,QtWebView
modules = Core,Gui,Multimedia,Network,Qml,Quick,QuickControls2
plugins = multimedia,qml

[android]

wheel_pyside =
wheel_shiboken =
plugins =

[nuitka]

macos.permissions =
mode = standalone
extra_args = --windows-console-mode=disable --windows-company-name="LoopNull Music" --windows-product-name="LoopNull Music" --windows-file-description="LoopNull Music native player" --windows-file-version=0.1.1.0 --windows-product-version=0.1.1.0 --noinclude-qt-translations --assume-yes-for-downloads --include-package=mutagen --include-data-dir=native/qml=native/qml --include-data-dir=native/resources=native/resources --noinclude-data-files=native/qml/preview/* --noinclude-data-files=PySide6/qml/Qt3D/* --noinclude-data-files=PySide6/qml/Qt5Compat/* --noinclude-data-files=PySide6/qml/QtCharts/* --noinclude-data-files=PySide6/qml/QtDataVisualization/* --noinclude-data-files=PySide6/qml/QtGraphs/* --noinclude-data-files=PySide6/qml/QtLocation/* --noinclude-data-files=PySide6/qml/QtMultimedia/* --noinclude-data-files=PySide6/qml/QtNetwork/* --noinclude-data-files=PySide6/qml/QtPositioning/* --noinclude-data-files=PySide6/qml/QtQuick3D/* --noinclude-data-files=PySide6/qml/QtRemoteObjects/* --noinclude-data-files=PySide6/qml/QtScxml/* --noinclude-data-files=PySide6/qml/QtSensors/* --noinclude-data-files=PySide6/qml/QtTest/* --noinclude-data-files=PySide6/qml/QtTextToSpeech/* --noinclude-data-files=PySide6/qml/QtWebChannel/* --noinclude-data-files=PySide6/qml/QtWebEngine/* --noinclude-data-files=PySide6/qml/QtWebSockets/* --noinclude-data-files=PySide6/qml/QtWebView/* --noinclude-dlls=*Qt63D* --noinclude-dlls=*Qt6Charts* --noinclude-dlls=*Qt6DataVisualization* --noinclude-dlls=*Qt6Graphs* --noinclude-dlls=*Qt6Location* --noinclude-dlls=*Qt6Pdf* --noinclude-dlls=*Qt6Positioning* --noinclude-dlls=*Qt6Quick3D* --noinclude-dlls=*Qt6RemoteObjects* --noinclude-dlls=*Qt6Scxml* --noinclude-dlls=*Qt6Sensors* --noinclude-dlls=*Qt6Test* --noinclude-dlls=*quicktest* --noinclude-dlls=*Qt6TextToSpeech* --noinclude-dlls=*Qt6VirtualKeyboard* --noinclude-dlls=*Qt6WebChannel* --noinclude-dlls=*Qt6WebEngine* --noinclude-dlls=*Qt6WebSockets* --noinclude-dlls=*Qt6WebView* --noinclude-dlls=*qtwebengine* --noinclude-dlls=*qtwebview*

[buildozer]

mode = debug
recipe_dir =
jars_dir =
ndk_path =
sdk_path =
local_libs =
arch =
