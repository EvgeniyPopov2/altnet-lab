// No browser permissions. Standard handles carry only local test images or call PCM.
// The parent starts one fixed mode per process and terminates it on lock or exit.
using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;
using System.Threading.Tasks;
using System.Linq;
using Windows.Media.Capture;
using Windows.Media.Capture.Frames;
using Windows.Graphics.Imaging;
using Windows.Storage.Streams;

class AltNetDevices {
    [StructLayout(LayoutKind.Sequential, Pack=2)]
    struct Format {
        public ushort tag, channels;
        public uint samples, bytes;
        public ushort alignment, bits, extra;
    }
    [StructLayout(LayoutKind.Sequential)]
    struct Header {
        public IntPtr data;
        public uint length, recorded;
        public UIntPtr user;
        public uint flags, loops;
        public IntPtr next, reserved;
    }
    [DllImport("winmm.dll")] static extern uint waveInOpen(out IntPtr handle,uint id,ref Format format,IntPtr callback,IntPtr user,uint flags);
    [DllImport("winmm.dll")] static extern uint waveInPrepareHeader(IntPtr handle,IntPtr header,int size);
    [DllImport("winmm.dll")] static extern uint waveInAddBuffer(IntPtr handle,IntPtr header,int size);
    [DllImport("winmm.dll")] static extern uint waveInStart(IntPtr handle);
    [DllImport("winmm.dll")] static extern uint waveInReset(IntPtr handle);
    [DllImport("winmm.dll")] static extern uint waveInClose(IntPtr handle);
    [DllImport("winmm.dll")] static extern uint waveOutOpen(out IntPtr handle,uint id,ref Format format,IntPtr callback,IntPtr user,uint flags);
    [DllImport("winmm.dll")] static extern uint waveOutPrepareHeader(IntPtr handle,IntPtr header,int size);
    [DllImport("winmm.dll")] static extern uint waveOutWrite(IntPtr handle,IntPtr header,int size);
    [DllImport("winmm.dll")] static extern uint waveOutReset(IntPtr handle);
    [DllImport("winmm.dll")] static extern uint waveOutClose(IntPtr handle);
    [DllImport("winmm.dll")] static extern uint waveOutUnprepareHeader(IntPtr handle,IntPtr header,int size);
    [DllImport("winmm.dll")] static extern uint waveInUnprepareHeader(IntPtr handle,IntPtr header,int size);
    static void Check(uint code){if(code!=0)throw new IOException();}
    static void Wait(IntPtr h, AutoResetEvent signal){
        while((Marshal.ReadInt32(h,24)&1)==0)if(!signal.WaitOne(4000))throw new TimeoutException();
    }
    static void Audio(bool record) {
        const int N=6;
        Format format=new Format{tag=1,channels=1,samples=16000,bytes=32000,alignment=2,bits=16};
        byte[] buf=new byte[640];
        var frames=new IntPtr[N];
        int size=Marshal.SizeOf(typeof(Header));
        Stream pipe=record?Console.OpenStandardOutput():Console.OpenStandardInput();
        using(var signal=new AutoResetEvent(false)){
            IntPtr device;
            var ev=signal.SafeWaitHandle.DangerousGetHandle();
            Check(record?waveInOpen(out device,uint.MaxValue,ref format,ev,IntPtr.Zero,0x50000):
                         waveOutOpen(out device,uint.MaxValue,ref format,ev,IntPtr.Zero,0x50000));
            try {
                for(int i=0;i<N;i++){
                    var h=frames[i]=Marshal.AllocHGlobal(size+buf.Length);
                    Marshal.StructureToPtr(new Header{data=h+size,length=(uint)buf.Length},h,false);
                    Check(record?waveInPrepareHeader(device,h,size):waveOutPrepareHeader(device,h,size));
                    if(record)Check(waveInAddBuffer(device,h,size));
                }
                if(record)Check(waveInStart(device));
                for(long i=0;;i++){
                    var h=frames[i%N];
                    if(record){
                        Wait(h,signal);
                        if(Marshal.ReadInt32(h,12)!=buf.Length)throw new IOException();
                        Marshal.Copy(h+size,buf,0,buf.Length);
                        Check(waveInAddBuffer(device,h,size));
                        pipe.Write(buf,0,buf.Length);pipe.Flush();
                    }else{
                        int read=0;
                        while(read<buf.Length){
                            int n=pipe.Read(buf,read,buf.Length-read);
                            if(n==0){for(int j=0;j<N&&j<i;j++)Wait(frames[j],signal);return;}
                            read+=n;
                        }
                        if(i>=N)Wait(h,signal);
                        Marshal.Copy(buf,0,h+size,buf.Length);
                        Check(waveOutWrite(device,h,size));
                    }
                }
            }finally{
                if(record)waveInReset(device);else waveOutReset(device);
                foreach(var h in frames)if(h!=IntPtr.Zero){
                    if(record)waveInUnprepareHeader(device,h,size);else waveOutUnprepareHeader(device,h,size);
                    Marshal.FreeHGlobal(h);
                }
                if(record)waveInClose(device);else waveOutClose(device);
            }
        }
    }
    static async Task Camera(){
        // Некоторые UVC-камеры после повторного открытия сообщают об
        // успешном запуске, но не присылают первый кадр. Только в этом
        // случае заново создаём сеанс, в пределах текущего запроса.
        if(!await ReadCamera(true)) {
            await Task.Delay(250);
            await ReadCamera(false);
        }
    }
    static async Task<bool> ReadCamera(bool first){
        using(var capture=new MediaCapture()){
            await WindowsRuntimeSystemExtensions.AsTask(capture.InitializeAsync(new MediaCaptureInitializationSettings{
                StreamingCaptureMode=StreamingCaptureMode.Video, MemoryPreference=MediaCaptureMemoryPreference.Cpu,
                SharingMode=MediaCaptureSharingMode.SharedReadOnly}));
            var source=capture.FrameSources.Values.First(s=>s.Info.SourceKind==MediaFrameSourceKind.Color);
            using(var reader=await WindowsRuntimeSystemExtensions.AsTask(capture.CreateFrameReaderAsync(source))){
                // Забираем кадр в момент уведомления. Если кодировщик занят,
                // освобождаем устаревший кадр и оставляем только самый свежий.
                var ready=new AutoResetEvent(false);
                MediaFrameReference pending=null;
                reader.FrameArrived += (sender,args)=>{
                    try{
                        var current=sender.TryAcquireLatestFrame();
                        if(current==null)return;
                        var old=Interlocked.Exchange(ref pending,current);
                        if(old!=null)old.Dispose();
                        ready.Set();
                    }catch(ObjectDisposedException){}
                };
                if(await WindowsRuntimeSystemExtensions.AsTask(reader.StartAsync())!=MediaFrameReaderStartStatus.Success)throw new IOException();
                var pipe=Console.OpenStandardOutput();
                var watch=System.Diagnostics.Stopwatch.StartNew();
                bool delivered=false;
                for(;;){
                    if(!ready.WaitOne(first && !delivered ? 3500 : 6500)){
                        if(first && !delivered)return false;
                        throw new IOException("timeout");
                    }
                    using(var frame=Interlocked.Exchange(ref pending,null)){
                        if(frame==null||frame.VideoMediaFrame==null||watch.ElapsedMilliseconds<90)continue;
                        watch.Restart();
                        using(var raw=frame.VideoMediaFrame.SoftwareBitmap)
                        using(var rgb=SoftwareBitmap.Convert(raw,BitmapPixelFormat.Bgra8,BitmapAlphaMode.Ignore))
                        using(var store=new InMemoryRandomAccessStream()){
                            var encoder=await WindowsRuntimeSystemExtensions.AsTask(BitmapEncoder.CreateAsync(BitmapEncoder.JpegEncoderId,store));
                            encoder.SetSoftwareBitmap(rgb);
                            encoder.BitmapTransform.ScaledWidth=480;
                            encoder.BitmapTransform.ScaledHeight=(uint)(480L*rgb.PixelHeight/rgb.PixelWidth);
                            await WindowsRuntimeSystemExtensions.AsTask(encoder.FlushAsync());
                            if(store.Size>131072)throw new IOException();
                            using(var input=new DataReader(store.GetInputStreamAt(0))){
                                var bytes=new byte[(int)store.Size];
                                if(await WindowsRuntimeSystemExtensions.AsTask<uint>(input.LoadAsync((uint)bytes.Length))!=bytes.Length)throw new IOException();
                                input.ReadBytes(bytes);pipe.Write(bytes,0,bytes.Length);pipe.Flush();delivered=true;
                            }
                        }
                    }
                }
            }
        }
    }
    [MTAThread]
    static int Main(string[] args){
        try {
            if(args.Length!=1||IntPtr.Size!=8)return 2;
            if(args[0]=="preview")Camera().GetAwaiter().GetResult();
            else if(args[0]=="speaker"||args[0]=="microphone")Audio(args[0]=="microphone");
            else return 2;
            return 0;
        }catch(Exception){return 1;}
    }
}
