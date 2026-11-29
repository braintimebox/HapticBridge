/*
 * HidFilter - upper filter for HID gamepads (KMDF)
 *
 * Hides the physical pad from every process except the bridge (ff_pad.exe),
 * so games enumerate only the virtual XInput pads.
 */

#include <ntddk.h>
#include <wdf.h>

/* Declared here because the WDK header does not expose it for all target versions. */
NTKERNELAPI PCHAR NTAPI PsGetProcessImageFileName(_In_ PEPROCESS Process);

#define HIDFILTER_POOL_TAG 'dFHb'
#define TARGET_HWID_PREFIX L"HID\\VID_0810&PID_0001"
#define ALLOWED_IMAGE      "ff_pad.exe"

typedef struct _DEVICE_CONTEXT {
    BOOLEAN IsTarget;
} DEVICE_CONTEXT, *PDEVICE_CONTEXT;

WDF_DECLARE_CONTEXT_TYPE_WITH_NAME(DEVICE_CONTEXT, GetDeviceContext)

/* Explicit prototypes: no EVT_ macros, they differ between WDF versions. */
NTSTATUS EvtDeviceAdd(WDFDRIVER Driver, PWDFDEVICE_INIT DeviceInit);
NTSTATUS EvtPrepareHardware(WDFDEVICE Device, WDFCMRESLIST ResourcesRaw, WDFCMRESLIST ResourcesTranslated);
NTSTATUS EvtFileCreate(WDFDEVICE Device, WDFREQUEST Request, WDFFILEOBJECT FileObject);
VOID     EvtInternalIoctl(WDFQUEUE Queue, WDFREQUEST Request, size_t OutLen, size_t InLen, ULONG Ioctl);

static NTSTATUS HidFilterQueryHardwareId(WDFDEVICE Device)
{
    NTSTATUS status;
    WDFMEMORY memory = NULL;
    size_t length = 0;
    PWCHAR buffer;
    PWCHAR entry;
    PWCHAR end;
    size_t prefixChars = wcslen(TARGET_HWID_PREFIX);
    NTSTATUS result = STATUS_NOT_FOUND;

    status = WdfDeviceAllocAndQueryProperty(Device,
                                            DevicePropertyHardwareID,
                                            NonPagedPoolNx,
                                            WDF_NO_OBJECT_ATTRIBUTES,
                                            &memory);
    if (!NT_SUCCESS(status)) {
        return status;
    }

    buffer = (PWCHAR)WdfMemoryGetBuffer(memory, &length);
    if (buffer != NULL && length >= sizeof(WCHAR)) {
        end = buffer + (length / sizeof(WCHAR));
        for (entry = buffer; entry < end && *entry != L'\0'; entry += wcslen(entry) + 1) {
            if (_wcsnicmp(entry, TARGET_HWID_PREFIX, prefixChars) == 0) {
                result = STATUS_SUCCESS;
                break;
            }
        }
    }

    WdfObjectDelete(memory);
    return result;
}

static BOOLEAN HidFilterCallerAllowed(VOID)
{
    const char *image = PsGetProcessImageFileName(PsGetCurrentProcess());
    if (image == NULL) {
        return FALSE;
    }
    return _stricmp(image, ALLOWED_IMAGE) == 0;
}

NTSTATUS DriverEntry(PDRIVER_OBJECT DriverObject, PUNICODE_STRING RegistryPath)
{
    WDF_DRIVER_CONFIG config;
    WDF_DRIVER_CONFIG_INIT(&config, EvtDeviceAdd);
    return WdfDriverCreate(DriverObject, RegistryPath, WDF_NO_OBJECT_ATTRIBUTES, &config, WDF_NO_HANDLE);
}

NTSTATUS EvtDeviceAdd(WDFDRIVER Driver, PWDFDEVICE_INIT DeviceInit)
{
    NTSTATUS status;
    WDF_OBJECT_ATTRIBUTES attributes;
    WDFDEVICE device;
    PDEVICE_CONTEXT context;
    WDF_FILEOBJECT_CONFIG fileConfig;
    WDF_IO_QUEUE_CONFIG queueConfig;

    UNREFERENCED_PARAMETER(Driver);

    WdfFdoInitSetFilter(DeviceInit);

    WDF_FILEOBJECT_CONFIG_INIT(&fileConfig, EvtFileCreate, WDF_NO_EVENT_CALLBACK, WDF_NO_EVENT_CALLBACK);
    WdfDeviceInitSetFileObjectConfig(DeviceInit, &fileConfig, WDF_NO_OBJECT_ATTRIBUTES);

    WDF_OBJECT_ATTRIBUTES_INIT_CONTEXT_TYPE(&attributes, DEVICE_CONTEXT);
    status = WdfDeviceCreate(&DeviceInit, &attributes, &device);
    if (!NT_SUCCESS(status)) {
        return status;
    }

    context = GetDeviceContext(device);
    context->IsTarget = FALSE;

    WDF_IO_QUEUE_CONFIG_INIT_DEFAULT_QUEUE(&queueConfig, WdfIoQueueDispatchParallel);
    queueConfig.EvtIoInternalDeviceControl = EvtInternalIoctl;
    return WdfIoQueueCreate(device, &queueConfig, WDF_NO_OBJECT_ATTRIBUTES, WDF_NO_HANDLE);
}

NTSTATUS EvtPrepareHardware(WDFDEVICE Device, WDFCMRESLIST ResourcesRaw, WDFCMRESLIST ResourcesTranslated)
{
    PDEVICE_CONTEXT context = GetDeviceContext(Device);
    UNREFERENCED_PARAMETER(ResourcesRaw);
    UNREFERENCED_PARAMETER(ResourcesTranslated);

    context->IsTarget = NT_SUCCESS(HidFilterQueryHardwareId(Device));
    if (context->IsTarget) {
        DbgPrint("HidFilter: hiding physical pad from non-bridge processes\n");
    }
    return STATUS_SUCCESS;
}

NTSTATUS EvtFileCreate(WDFDEVICE Device, WDFREQUEST Request, WDFFILEOBJECT FileObject)
{
    PDEVICE_CONTEXT context = GetDeviceContext(Device);
    UNREFERENCED_PARAMETER(FileObject);

    if (context->IsTarget && !HidFilterCallerAllowed()) {
        WdfRequestComplete(Request, STATUS_ACCESS_DENIED);
        return STATUS_ACCESS_DENIED;
    }
    return STATUS_SUCCESS;
}

VOID EvtInternalIoctl(WDFQUEUE Queue, WDFREQUEST Request, size_t OutLen, size_t InLen, ULONG Ioctl)
{
    WDFIOTARGET target = WdfDeviceGetIoTarget(WdfIoQueueGetDevice(Queue));
    WDF_REQUEST_SEND_OPTIONS options;
    NTSTATUS status;

    UNREFERENCED_PARAMETER(OutLen);
    UNREFERENCED_PARAMETER(InLen);
    UNREFERENCED_PARAMETER(Ioctl);

    WDF_REQUEST_SEND_OPTIONS_INIT(&options, WDF_REQUEST_SEND_OPTION_SEND_AND_FORGET);
    status = WdfRequestSend(Request, target, &options);
    if (!NT_SUCCESS(status)) {
        WdfRequestComplete(Request, status);
    }
}
