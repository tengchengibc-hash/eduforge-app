@echo off
pushd "%~dp0"
python "%~dp0run_factory.py" --port 8765 %*
popd
pause
