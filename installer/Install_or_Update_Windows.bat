@echo off
chcp 65001 >NUL
setlocal EnableExtensions DisableDelayedExpansion

set "PLUGIN_NAME=TimelineGeotag.lrplugin"
set "SCRIPT_DIR=%~dp0"
set "UNINSTALL=0"
set "NON_INTERACTIVE=0"
set "TARGET_DIR_ARG="
set "EXIT_CODE=0"

if "%TIMELINE_GEOTAG_NONINTERACTIVE%"=="1" set "NON_INTERACTIVE=1"

:strip_script_dir_slash
if "%SCRIPT_DIR:~-1%"=="\" (
    set "SCRIPT_DIR=%SCRIPT_DIR:~0,-1%"
    goto :strip_script_dir_slash
)

:parse_args
if "%~1"=="" goto :args_done
if /I "%~1"=="--uninstall" (
    set "UNINSTALL=1"
    shift
    goto :parse_args
)
if /I "%~1"=="--non-interactive" (
    set "NON_INTERACTIVE=1"
    shift
    goto :parse_args
)
if /I "%~1"=="--target-dir" goto :parse_target_dir
if /I "%~1"=="-h" goto :show_help
if /I "%~1"=="--help" goto :show_help
if "%~1"=="/?" goto :show_help
echo [ERROR] Unknown option: %~1
set "EXIT_CODE=1"
goto :done

:parse_target_dir
if "%~2"=="" (
    echo [ERROR] --target-dir requires a directory path.
    set "EXIT_CODE=1"
    goto :done
)
set "TARGET_DIR_ARG=%~2"
shift
shift
goto :parse_args

:show_help
echo Usage: Install_or_Update_Windows.bat [OPTIONS]
echo.
echo Options:
echo   --uninstall          Remove TimelineGeotag.lrplugin from the target Modules directory
echo   --non-interactive    Skip pause prompt (also enabled by TIMELINE_GEOTAG_NONINTERACTIVE=1)
echo   --target-dir ^<dir^>   Override Lightroom Modules directory (highest priority)
echo   -h, --help, /?       Show this help message
set "EXIT_CODE=0"
goto :done

:args_done
set "INSTALL_BASE="
if defined TARGET_DIR_ARG set "INSTALL_BASE=%TARGET_DIR_ARG%"
if not defined INSTALL_BASE if defined TIMELINE_GEOTAG_INSTALL_DIR set "INSTALL_BASE=%TIMELINE_GEOTAG_INSTALL_DIR%"
if not defined INSTALL_BASE if defined APPDATA set "INSTALL_BASE=%APPDATA%\Adobe\Lightroom\Modules"

if not defined INSTALL_BASE (
    echo [ERROR] Could not resolve target Modules directory. Pass --target-dir ^<dir^>.
    set "EXIT_CODE=1"
    goto :done
)

:strip_install_base_slash
if "%INSTALL_BASE:~-1%"=="\" (
    set "INSTALL_BASE=%INSTALL_BASE:~0,-1%"
    goto :strip_install_base_slash
)

if "%INSTALL_BASE%"=="" (
    echo [ERROR] Refusing empty target directory.
    set "EXIT_CODE=1"
    goto :done
)

set "SOURCE_PLUGIN=%SCRIPT_DIR%\%PLUGIN_NAME%"
set "TARGET_PLUGIN=%INSTALL_BASE%\%PLUGIN_NAME%"
set "STAGING_PLUGIN=%INSTALL_BASE%\%PLUGIN_NAME%.staging"
set "BACKUP_PLUGIN=%INSTALL_BASE%\%PLUGIN_NAME%.backup"

for %%A in ("%TARGET_PLUGIN%") do set "TARGET_BASENAME=%%~nxA"
if /I not "%TARGET_BASENAME%"=="%PLUGIN_NAME%" (
    echo [ERROR] Refusing target whose basename is not %PLUGIN_NAME%: "%TARGET_PLUGIN%"
    set "EXIT_CODE=1"
    goto :done
)

set "TARGET_ATTR="
if exist "%TARGET_PLUGIN%" (
    for %%A in ("%TARGET_PLUGIN%") do set "TARGET_ATTR=%%~aA"
)
if defined TARGET_ATTR (
    echo "%TARGET_ATTR%" | "%SystemRoot%\System32\find.exe" /I "l" >NUL
    if not errorlevel 1 (
        echo [ERROR] Refusing to modify symbolic link or junction at target: "%TARGET_PLUGIN%"
        set "EXIT_CODE=1"
        goto :done
    )
    echo "%TARGET_ATTR%" | "%SystemRoot%\System32\find.exe" /I "d" >NUL
    if errorlevel 1 (
        echo [ERROR] Target exists and is not a directory: "%TARGET_PLUGIN%"
        set "EXIT_CODE=1"
        goto :done
    )
)

rem Warn cleanly if Adobe Lightroom Classic is running
"%SystemRoot%\System32\tasklist.exe" /FI "IMAGENAME eq Lightroom.exe" 2>NUL | "%SystemRoot%\System32\find.exe" /I "Lightroom.exe" >NUL
if not errorlevel 1 (
    echo [WARN] Adobe Lightroom Classic ^(Lightroom.exe^) is currently running.
    echo [WARN] Close Lightroom Classic if files are locked, or restart it after this operation.
)

if "%UNINSTALL%"=="1" goto :do_uninstall

rem ---------------------------------------------------------------------------
rem Install / Update flow
rem ---------------------------------------------------------------------------
if not exist "%SOURCE_PLUGIN%\Info.lua" (
    echo [ERROR] Source plugin not found next to this installer:
    echo         "%SOURCE_PLUGIN%"
    echo [HINT]  Extract the full release ZIP archive and run this script from the extracted folder.
    set "EXIT_CODE=1"
    goto :done
)

if /I "%SOURCE_PLUGIN%"=="%TARGET_PLUGIN%" (
    echo [ERROR] Source and target plugin directories are identical: "%TARGET_PLUGIN%"
    set "EXIT_CODE=1"
    goto :done
)

if not exist "%INSTALL_BASE%" (
    mkdir "%INSTALL_BASE%" 2>NUL
    if errorlevel 1 (
        echo [ERROR] Failed to create Modules directory: "%INSTALL_BASE%"
        set "EXIT_CODE=1"
        goto :done
    )
)

if exist "%STAGING_PLUGIN%" rmdir /S /Q "%STAGING_PLUGIN%" 2>NUL
if exist "%STAGING_PLUGIN%" (
    echo [ERROR] Could not clear leftover staging folder: "%STAGING_PLUGIN%"
    set "EXIT_CODE=1"
    goto :done
)

if exist "%BACKUP_PLUGIN%" rmdir /S /Q "%BACKUP_PLUGIN%" 2>NUL
if exist "%BACKUP_PLUGIN%" (
    echo [ERROR] Could not clear leftover backup folder: "%BACKUP_PLUGIN%"
    set "EXIT_CODE=1"
    goto :done
)

mkdir "%STAGING_PLUGIN%" 2>NUL
if errorlevel 1 goto :stage_failed

if exist "%SystemRoot%\System32\robocopy.exe" (
    "%SystemRoot%\System32\robocopy.exe" "%SOURCE_PLUGIN%" "%STAGING_PLUGIN%" /E /R:1 /W:1 /NFL /NDL /NJH /NJS /NC /NS >NUL
    if errorlevel 8 goto :stage_failed
) else (
    "%SystemRoot%\System32\xcopy.exe" "%SOURCE_PLUGIN%" "%STAGING_PLUGIN%\" /E /I /H /Y /Q >NUL
    if errorlevel 1 goto :stage_failed
)

if not exist "%STAGING_PLUGIN%\Info.lua" goto :stage_failed

set "HAD_EXISTING=0"
set "ACTION=Installed"
if exist "%TARGET_PLUGIN%" (
    set "HAD_EXISTING=1"
    set "ACTION=Updated"
    move /Y "%TARGET_PLUGIN%" "%BACKUP_PLUGIN%" >NUL 2>&1
    if errorlevel 1 goto :lock_failed
)

move /Y "%STAGING_PLUGIN%" "%TARGET_PLUGIN%" >NUL 2>&1
if errorlevel 1 goto :swap_failed

if "%HAD_EXISTING%"=="1" (
    if exist "%BACKUP_PLUGIN%" rmdir /S /Q "%BACKUP_PLUGIN%" 2>NUL
)

echo [OK] %ACTION% %PLUGIN_NAME% successfully:
echo      %TARGET_PLUGIN%
echo.
echo Next steps:
echo   1. Restart Adobe Lightroom Classic ^(or open File ^> Plug-in Manager ^> Reload Plug-in^).
echo   2. In Plug-in Manager, confirm Timeline Geotag is listed and enabled.
echo.
echo Windows SmartScreen note:
echo   If Windows Defender SmartScreen prompts on first run, click "More info" then "Run anyway".
set "EXIT_CODE=0"
goto :done

:stage_failed
echo [ERROR] Failed to stage plugin files into: %STAGING_PLUGIN%
if exist "%STAGING_PLUGIN%" rmdir /S /Q "%STAGING_PLUGIN%" 2>NUL
set "EXIT_CODE=1"
goto :done

:lock_failed
echo [ERROR] Could not replace existing plugin folder ^(files may be locked by Lightroom Classic^):
echo         %TARGET_PLUGIN%
echo [HINT]  Close Adobe Lightroom Classic completely and re-run this installer.
if exist "%STAGING_PLUGIN%" rmdir /S /Q "%STAGING_PLUGIN%" 2>NUL
set "EXIT_CODE=1"
goto :done

:swap_failed
echo [ERROR] Failed to move staged plugin into place: %TARGET_PLUGIN%
if "%HAD_EXISTING%"=="1" (
    if exist "%BACKUP_PLUGIN%" (
        echo [INFO] Rolling back previous installation...
        move /Y "%BACKUP_PLUGIN%" "%TARGET_PLUGIN%" >NUL 2>&1
        if errorlevel 1 (
            echo [ERROR] Rollback failed. Backup remains at: "%BACKUP_PLUGIN%"
        ) else (
            echo [INFO] Previous installation restored safely.
        )
    )
)
if exist "%STAGING_PLUGIN%" rmdir /S /Q "%STAGING_PLUGIN%" 2>NUL
set "EXIT_CODE=1"
goto :done

:do_uninstall
if not exist "%TARGET_PLUGIN%" (
    echo [INFO] %PLUGIN_NAME% is not installed at: "%TARGET_PLUGIN%"
    set "EXIT_CODE=0"
    goto :done
)

if exist "%BACKUP_PLUGIN%" rmdir /S /Q "%BACKUP_PLUGIN%" 2>NUL
move /Y "%TARGET_PLUGIN%" "%BACKUP_PLUGIN%" >NUL 2>&1
if errorlevel 1 (
    echo [ERROR] Could not remove plugin folder ^(files may be locked by Lightroom Classic^):
    echo         "%TARGET_PLUGIN%"
    echo [HINT]  Close Adobe Lightroom Classic completely and re-run with --uninstall.
    set "EXIT_CODE=1"
    goto :done
)

rmdir /S /Q "%BACKUP_PLUGIN%" 2>NUL
echo [OK] Uninstalled %PLUGIN_NAME% from:
echo      %TARGET_PLUGIN%
echo [INFO] Restart Adobe Lightroom Classic if it is open.
set "EXIT_CODE=0"
goto :done

:done
if "%NON_INTERACTIVE%"=="0" (
    echo.
    pause
)
endlocal & exit /b %EXIT_CODE%
