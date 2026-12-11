"""Listener detection must not confuse recently closed sockets with live servers."""
from pathlib import Path
import errno,socket,sys,unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from start_all import available,main


class LauncherRestart(unittest.TestCase):
    def test_ipv4_listener_is_busy(self):
        with socket.socket() as server:
            server.bind(('127.0.0.1',0));server.listen()
            self.assertFalse(available(server.getsockname()[1]))

    def test_time_wait_is_not_a_live_server(self):
        server=socket.socket();server.bind(('127.0.0.1',0));server.listen()
        port=server.getsockname()[1]
        client=socket.create_connection(('127.0.0.1',port))
        accepted,_=server.accept()
        accepted.shutdown(socket.SHUT_RDWR);accepted.close()
        client.close();server.close()
        self.assertTrue(available(port))

    def test_ipv6_only_listener_is_busy(self):
        try:
            server=socket.socket(socket.AF_INET6)
            server.setsockopt(socket.IPPROTO_IPV6,socket.IPV6_V6ONLY,1)
            server.bind(('::1',0));server.listen()
        except OSError:
            self.skipTest('IPv6 is unavailable')
        with server:self.assertFalse(available(server.getsockname()[1]))

    def test_ipv6_unavailable_does_not_break_ipv4(self):
        real_socket=socket.socket
        def socket_factory(family=socket.AF_INET,*args,**kwargs):
            if family==socket.AF_INET6:raise OSError(errno.EAFNOSUPPORT,'No IPv6')
            return real_socket(family,*args,**kwargs)
        with real_socket() as reserved:
            reserved.bind(('127.0.0.1',0));port=reserved.getsockname()[1]
        with patch('start_all.socket.socket',side_effect=socket_factory):
            self.assertTrue(available(port))

    def test_error_names_actual_selected_ports(self):
        from contextlib import redirect_stderr
        from io import StringIO
        output=StringIO()
        with patch('sys.argv',['start_all.py','--admin-port','8511','--model-port','8512']),patch('start_all.available',side_effect=[False,True]),redirect_stderr(output):
            with self.assertRaises(SystemExit):main()
        self.assertIn('8511',output.getvalue())
        self.assertNotIn('8501 또는 8502',output.getvalue())
        self.assertIn('lsof -nP -iTCP:8511 -sTCP:LISTEN',output.getvalue())


if __name__=='__main__':unittest.main()
