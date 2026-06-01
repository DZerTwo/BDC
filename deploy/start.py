#!/usr/bin/env python3
"""不动产登记知识图谱 - 一键启动可视化"""
import http.server, socketserver, sys, webbrowser, os, time

os.chdir(os.path.dirname(os.path.abspath(__file__)))
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8080

class Q(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a): pass

print()
print("  \u25c6 \u4e0d\u52a8\u4ea7\u767b\u8bb0\u77e5\u8bc6\u56fe\u8c31")
print(f"  http://localhost:{PORT}")
print()
time.sleep(0.3)
webbrowser.open(f"http://localhost:{PORT}")

with socketserver.TCPServer(("", PORT), Q) as s:
    try: s.serve_forever()
    except KeyboardInterrupt: print("\n\u5df2\u505c\u6b62")
