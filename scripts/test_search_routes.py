#!/usr/bin/env python3
"""
测试脚本：检查 search 蓝图是否真的注册到 Flask 应用
"""
import sys
import os

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)


def main():
    # 从 systemd service 文件读取环境变量
    service_file = "/etc/systemd/system/grade7-new.service"
    if os.path.exists(service_file):
        with open(service_file, "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("Environment="):
                    env_str = line.split("=", 1)[1].strip().strip('"')
                    if "=" in env_str:
                        key, value = env_str.split("=", 1)
                        os.environ[key.strip()] = value.strip()

    if os.path.exists("/opt/grade7-new"):
        os.chdir("/opt/grade7-new")
    else:
        os.chdir(PROJECT_ROOT)

    from app import create_app

    app = create_app()

    print("=" * 60)
    print("Flask 应用中的 /search 路由：")
    print("=" * 60)

    found = False
    for rule in app.url_map.iter_rules():
        if str(rule).startswith('/search'):
            methods = getattr(rule, 'methods', set())
            print(f"  {list(methods)} {rule}")
            found = True

    if not found:
        print("  ❌ 未找到任何 /search 开头的路由！")

    print()
    print("=" * 60)
    print("所有蓝图列表：")
    print("=" * 60)
    for bp_name, bp in app.blueprints.items():
        print(f"  - {bp_name}: {bp}")


if __name__ == "__main__":
    main()

