from dataclasses import dataclass
from threading import Lock

from pycaw.pycaw import AudioUtilities, EDataFlow, ERole
from pycaw.constants import DEVICE_STATE, AudioDeviceState


@dataclass
class AudioOutputDevice:
    """音频输出设备信息。"""
    id: str
    name: str
    is_default: bool


class VolumeManager:
    def __init__(self):
        self.lock = Lock()
        self.volume_interface = None
        self._init_volume_interface()

    def _init_volume_interface(self):
        """绑定当前系统默认输出设备的音量接口。"""
        self.volume_interface = None
        try:
            device = AudioUtilities.GetSpeakers()
            if device and hasattr(device, "EndpointVolume"):
                self.volume_interface = device.EndpointVolume
        except Exception:
            self.volume_interface = None

    def get_output_devices(self) -> list[AudioOutputDevice]:
        """枚举所有可用的音频输出设备。"""
        try:
            all_devices = AudioUtilities.GetAllDevices(
                data_flow=EDataFlow.eRender.value,
                device_state=DEVICE_STATE.ACTIVE.value,
            )
            default_device = AudioUtilities.GetSpeakers()
            default_id = default_device.id if default_device else None

            result: list[AudioOutputDevice] = []
            for device in all_devices:
                # 仅保留处于活动状态的播放设备
                if device.state != AudioDeviceState.Active:
                    continue
                name = device.FriendlyName or "未知设备"
                result.append(
                    AudioOutputDevice(
                        id=device.id,
                        name=name,
                        is_default=(device.id == default_id),
                    )
                )
            return result
        except Exception:
            return []

    def get_current_device_id(self) -> str | None:
        """获取当前默认输出设备 ID。"""
        try:
            device = AudioUtilities.GetSpeakers()
            return device.id if device else None
        except Exception:
            return None

    def get_current_device_name(self) -> str:
        """获取当前默认输出设备的友好名称。"""
        try:
            device = AudioUtilities.GetSpeakers()
            if device and device.FriendlyName:
                return device.FriendlyName
        except Exception:
            pass
        return "默认输出"

    def set_output_device(self, device_id: str) -> bool:
        """切换系统默认音频输出设备。"""
        with self.lock:
            try:
                # 同时设置控制台、多媒体、通信三种角色，与系统托盘切换行为一致
                AudioUtilities.SetDefaultDevice(
                    device_id,
                    roles=[
                        ERole.eConsole,
                        ERole.eMultimedia,
                        ERole.eCommunications,
                    ],
                )
                self._init_volume_interface()
                return self.volume_interface is not None
            except Exception:
                return False

    def get_volume(self) -> float:
        with self.lock:
            if self.volume_interface is None:
                self._init_volume_interface()
            if self.volume_interface:
                return self.volume_interface.GetMasterVolumeLevelScalar() * 100
            return 0.0

    def set_volume(self, volume: float):
        with self.lock:
            if self.volume_interface is None:
                self._init_volume_interface()
            if self.volume_interface:
                clamped = max(0.0, min(100.0, volume))
                self.volume_interface.SetMasterVolumeLevelScalar(clamped / 100, None)

    def get_mute(self) -> bool:
        with self.lock:
            if self.volume_interface is None:
                self._init_volume_interface()
            if self.volume_interface:
                return self.volume_interface.GetMute()
            return False

    def set_mute(self, mute: bool):
        with self.lock:
            if self.volume_interface is None:
                self._init_volume_interface()
            if self.volume_interface:
                self.volume_interface.SetMute(mute, None)

    def toggle_mute(self) -> bool:
        with self.lock:
            if self.volume_interface is None:
                self._init_volume_interface()
            if self.volume_interface:
                current = self.volume_interface.GetMute()
                self.volume_interface.SetMute(not current, None)
                return not current
            return False

    def increase_volume(self, step: float = 5.0) -> float:
        current = self.get_volume()
        new_volume = min(100.0, current + step)
        self.set_volume(new_volume)
        return new_volume

    def decrease_volume(self, step: float = 5.0) -> float:
        current = self.get_volume()
        new_volume = max(0.0, current - step)
        self.set_volume(new_volume)
        return new_volume
