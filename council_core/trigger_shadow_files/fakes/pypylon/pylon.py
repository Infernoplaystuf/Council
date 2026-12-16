"""
A stand-in for pypylon.pylon for the shadow run (council_core.trigger_
shadow): one pretend Basler camera on the virtual clock. Software triggers
and kept pictures are recorded in _shadow.EVENTS; nothing is written.
What it does not know (image event handlers, chunk data...) raises
NotFaked, and the original is then "not compared".
"""
import _shadow


class NotFaked(Exception):
    """The shadow camera does not do this."""


class GenericException(Exception):
    pass


class RuntimeException(GenericException):
    pass


class TimeoutException(GenericException):
    pass


class LogicalErrorException(GenericException):
    pass


class AccessException(GenericException):
    pass


GrabStrategy_OneByOne = 0
GrabStrategy_LatestImageOnly = 1
GrabStrategy_LatestImages = 2
GrabStrategy_UpcomingImage = 3
TimeoutHandling_Return = 0
TimeoutHandling_ThrowException = 1
GrabLoop_ProvidedByInstantCamera = 0
GrabLoop_ProvidedByUser = 1
RegistrationMode_Append = 0
RegistrationMode_ReplaceAll = 1
Cleanup_Delete = 0
Cleanup_None = 1
PixelType_Mono8 = "Mono8"
PixelType_Mono12 = "Mono12"
PixelType_Mono16 = "Mono16"
PixelType_BGR8packed = "BGR8"
PixelType_RGB8packed = "RGB8"
OutputBitAlignment_MsbAligned = "MsbAligned"
OutputBitAlignment_LsbAligned = "LsbAligned"
ImageFileFormat_Png = "png"
ImageFileFormat_Tiff = "tiff"
ImageFileFormat_Bmp = "bmp"
ImageFileFormat_Jpeg = "jpeg"
ImageFileFormat_Raw = "raw"


def __getattr__(name):
    if name[:1].isupper() and "_" in name:      # another constant
        return name
    raise AttributeError(name)


def IsWritable(node):
    return True


def IsReadable(node):
    return True


def IsAvailable(node):
    return True


def IsImplemented(node):
    return True


class _Node:
    def __init__(self, camera, name):
        self._camera = camera
        self._name = name
        self.Node = self

    def SetValue(self, value, *a):
        self._camera._values[self._name] = value

    def GetValue(self, *a):
        return self._camera._values.get(self._name, _DEFAULTS.get(
            self._name, 0))

    @property
    def Value(self):
        return self.GetValue()

    @Value.setter
    def Value(self, value):
        self.SetValue(value)

    def GetMin(self):
        return 0

    def GetMax(self):
        return 1_000_000

    def GetInc(self):
        return 1

    @property
    def Min(self):
        return 0

    @property
    def Max(self):
        return 1_000_000

    @property
    def Inc(self):
        return 1

    def Execute(self, *a):
        if self._name in ("TriggerSoftware", "SoftwareSignalPulse"):
            self._camera.ExecuteSoftwareTrigger()

    def IsDone(self):
        return True

    def GetSymbolics(self):
        return ["Off", "On", "Software", "Line1", "Mono8", "Mono12",
                "FrameStart"]

    def __call__(self, *a):
        return self.Execute(*a)

    def __int__(self):
        return int(self.GetValue() or 0)

    def __float__(self):
        return float(self.GetValue() or 0)


_DEFAULTS = {"Width": _shadow.WIDTH, "Height": _shadow.HEIGHT,
             "WidthMax": _shadow.WIDTH, "HeightMax": _shadow.HEIGHT,
             "SensorWidth": _shadow.WIDTH, "SensorHeight": _shadow.HEIGHT,
             "TriggerMode": "Off", "PixelFormat": "Mono8",
             "ExposureTime": 5000.0, "ExposureTimeAbs": 5000.0,
             "AcquisitionFrameRate": 10.0, "AcquisitionFrameRateAbs": 10.0,
             "ResultingFrameRate": 10.0, "ResultingFrameRateAbs": 10.0,
             "DeviceModelName": "acA640-90um (shadow)"}


class DeviceInfo:
    def GetModelName(self):
        return "acA640-90um (shadow)"

    def GetSerialNumber(self):
        return "00000000"

    def GetFriendlyName(self):
        return "Basler acA640-90um (shadow)"

    def GetDeviceClass(self):
        return "BaslerUsb"

    def GetFullName(self):
        return "shadow#0"

    def GetVendorName(self):
        return "Basler"

    def GetUserDefinedName(self):
        return ""

    def GetIpAddress(self):
        return "192.168.0.10"


class _Factory:
    def EnumerateDevices(self, *a):
        return [DeviceInfo()]

    GetDevices = EnumerateDevices

    def CreateFirstDevice(self, *a):
        return DeviceInfo()

    def CreateDevice(self, *a):
        return DeviceInfo()


_FACTORY = _Factory()


class TlFactory:
    @staticmethod
    def GetInstance():
        return _FACTORY


class GrabResult:
    def __init__(self, k, ok=True):
        self._k = k
        self._ok = ok
        self._array = _shadow.picture(k, _variant_for_pixels()) if ok \
            else None

    def GrabSucceeded(self):
        return self._ok

    def GetArray(self):
        return self._array

    @property
    def Array(self):
        return self._array

    def Release(self):
        pass

    def IsValid(self):
        return True

    @property
    def Width(self):
        return _shadow.WIDTH

    @property
    def Height(self):
        return _shadow.HEIGHT

    def GetWidth(self):
        return _shadow.WIDTH

    def GetHeight(self):
        return _shadow.HEIGHT

    @property
    def BlockID(self):
        return self._k

    @property
    def ImageNumber(self):
        return self._k + 1

    def GetImageNumber(self):
        return self._k + 1

    @property
    def TimeStamp(self):
        return int(_shadow.NOW[0] * 1e9)

    def GetTimeStamp(self):
        return int(_shadow.NOW[0] * 1e9)

    @property
    def ErrorCode(self):
        return 0

    @property
    def ErrorDescription(self):
        return "" if self._ok else "timeout"

    def GetErrorDescription(self):
        return self.ErrorDescription

    @property
    def PixelType(self):
        return _variant_for_pixels()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _variant_for_pixels():
    return _shadow.VARIANT[0]


class InstantCamera:
    def __init__(self, device=None):
        object.__setattr__(self, "_values", {})
        object.__setattr__(self, "_open", False)
        object.__setattr__(self, "_grabbing", False)
        object.__setattr__(self, "_pending", 0)
        object.__setattr__(self, "_max", None)
        object.__setattr__(self, "_taken", 0)

    def __getattr__(self, name):
        if name.startswith("Register") or name in ("GrabOne",):
            raise NotFaked(f"pylon.InstantCamera.{name}")
        if name[:1].isupper():
            return _Node(self, name)
        raise AttributeError(name)

    def __setattr__(self, name, value):
        object.__setattr__(self, name, value)

    def Attach(self, *a):
        pass

    def Open(self):
        self._open = True

    def Close(self):
        self._open = False

    def IsOpen(self):
        return self._open

    def DestroyDevice(self):
        pass

    def DetachDevice(self):
        pass

    def IsPylonDeviceAttached(self):
        return True

    def GetDeviceInfo(self):
        return DeviceInfo()

    def StartGrabbing(self, *a):
        self._grabbing = True

    def StartGrabbingMax(self, count, *a):
        self._grabbing = True
        self._max = int(count)

    def StopGrabbing(self):
        self._grabbing = False

    def IsGrabbing(self):
        return self._grabbing

    def _triggered(self):
        mode = str(self._values.get("TriggerMode", "Off"))
        return mode == "On"

    def WaitForFrameTriggerReady(self, timeout_ms=0, *a):
        return True

    def CanWaitForFrameTriggerReady(self):
        return True

    def ExecuteSoftwareTrigger(self):
        _shadow.advance(0.0002)
        _shadow.record("trigger")
        self._pending += 1

    def RetrieveResult(self, timeout_ms=5000, handling=1):
        if not self._grabbing:
            raise RuntimeException("not grabbing")
        if self._triggered():
            if self._pending <= 0:
                _shadow.advance(max(0.0, timeout_ms / 1000.0))
                if handling == TimeoutHandling_ThrowException:
                    raise TimeoutException("no picture in time")
                return GrabResult(_shadow.FRAME[0], ok=False)
            self._pending -= 1
            _shadow.advance(0.005)
            _shadow.FRAME[0] += 1
            k = _shadow.FRAME[0]
        else:
            k = _shadow.next_frame_free_run()
        self._taken += 1
        if self._max is not None and self._taken >= self._max:
            self._grabbing = False
        return GrabResult(k)

    def GrabOne(self, timeout_ms=5000, *a):
        raise NotFaked("pylon.InstantCamera.GrabOne")

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class InstantCameraArray:
    def __init__(self, n=1):
        self._cams = [InstantCamera() for _ in range(max(1, int(n)))]

    def __getitem__(self, i):
        return self._cams[i]

    def __len__(self):
        return len(self._cams)

    def __iter__(self):
        return iter(self._cams)

    def GetSize(self):
        return len(self._cams)

    def Open(self):
        for c in self._cams:
            c.Open()

    def Close(self):
        for c in self._cams:
            c.Close()

    def StartGrabbing(self, *a):
        for c in self._cams:
            c.StartGrabbing()

    def StopGrabbing(self):
        for c in self._cams:
            c.StopGrabbing()

    def IsGrabbing(self):
        return any(c.IsGrabbing() for c in self._cams)

    def RetrieveResult(self, timeout_ms=5000, handling=1):
        return self._cams[0].RetrieveResult(timeout_ms, handling)


class _Converted:
    def __init__(self, array):
        self._array = array

    def GetArray(self):
        return self._array

    @property
    def Array(self):
        return self._array


class ImageFormatConverter:
    def __init__(self):
        self.OutputPixelFormat = PixelType_Mono8
        self.OutputBitAlignment = OutputBitAlignment_MsbAligned

    def Convert(self, result):
        k = getattr(result, "_k", _shadow.FRAME[0])
        fmt = str(self.OutputPixelFormat)
        if "BGR" in fmt or "RGB" in fmt:
            return _Converted(_shadow.picture(k, "color", channels=3))
        if "16" in fmt or "12" in fmt:
            return _Converted(_shadow.picture(k, "mono12"))
        return _Converted(_shadow.picture(k, "mono8"))

    def ImageHasDestinationFormat(self, result):
        return False


class PylonImage:
    def __init__(self):
        self._k = _shadow.FRAME[0]

    def AttachGrabResultBuffer(self, result):
        self._k = getattr(result, "_k", _shadow.FRAME[0])

    def Save(self, fmt, path, *a):
        _shadow.record("keep", frame=self._k)

    def Release(self):
        pass


class FeaturePersistence:
    @staticmethod
    def Load(*a):
        pass

    @staticmethod
    def Save(*a):
        pass


class ImageEventHandler:
    pass


class ConfigurationEventHandler:
    pass


class SoftwareTriggerConfiguration(ConfigurationEventHandler):
    pass


class AcquireContinuousConfiguration(ConfigurationEventHandler):
    pass


class ImageWindow:
    def __getattr__(self, name):
        return lambda *a, **k: None


def DisplayImage(*a, **k):
    pass
