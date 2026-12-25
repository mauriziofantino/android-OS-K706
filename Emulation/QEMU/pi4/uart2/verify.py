from pathlib import Path
import subprocess,socket,os,time,sys
root=Path.cwd()
sockname='uart2/test.sock'
assert not Path(sockname).exists()
with socket.socket(socket.AF_UNIX) as host:
    host.bind(sockname)
    host.listen(1)
    host.settimeout(9)
    with open('uart2/test.log','wb') as log:
        vm=subprocess.Popen(sys.argv[1:],stdin=subprocess.DEVNULL,stdout=log,stderr=log)
        try:
            client,_=host.accept()
            with client:
                client.settimeout(10)
                def read_exact(size):
                    buf=bytearray()
                    while len(buf)<size:
                        packet=client.recv(size-len(buf))
                        if not packet:
                            raise EOFError()
                        buf.extend(packet)
                    return bytes(buf)
                assert read_exact(10)==b'K706-UART2'
                data=bytes(range(256))
                for i in range(0,256,32):
                    client.sendall(data[i:i+32])
                    time.sleep(0.012)
                assert read_exact(256)==data
                print('UART2 binary RX/TX OK: 256/256',flush=True)
                time.sleep(2)
        finally:
            if vm.poll() is None:
                vm.terminate()
            vm.wait(timeout=8)
            os.unlink(sockname)
