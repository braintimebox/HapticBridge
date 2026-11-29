/*
 * HidFilter - upper filter driver for HID devices (WDF/KMDF)
 *
 * Hides selected physical HID gamepads from every process except the bridge
 * (ff_pad.exe), so games see only the virtual XInput pads.
 *
 * Target device is matched by hardware ID prefix on prepare-hardware.
 * Build: MSBuild + WDK (see ../build.cmd), sign with test cert.
 */

#include <ntddk.h>
#include <wdf.h>
#include <hidport.h>

#define HIDFILTER_POOL_TAG 'dFHb'

#define TARGET_HWID_PREFIX L"HID\\VID_0810&PID_0001"
#define ALLOWED_IMAGE_NAME  L"ff_pad.exe"

typedef struct _DEVICE_CONTEXT {
    BOOLEAN IsTarget;
} DEVICE_CONTEXT, *PDEVICE_CONTEXT;

WDF_DECLARE_CONTEXT_TYPE_WITH_NAME(DEVICE_CONTEXT, GetDeviceContext)

DRIVER_INITIALIZE DriverEntry;
EVT_WDF_DRIVER_DEVICE_ADD HidFilterEvtDeviceAdd;
EVT_WDF_DEVICE_PREPARE_HARDWARE HidFilterEvtPrepareHardware;
EVT_WDF_FILE_CREATE HidFilterEvtFileCreate;
EVT_WDF_IO_QUEUE_IO_INTERNAL_DEVICE_CONTROL HidFilterEvtInternalIoctl;

NTSTATUS DriverEntry(_In_ PDRIVER_OBJECT DriverObject, _In_ PUNICODE_STRING RegistryPath)
{
    WDF_DRIVER_CONFIG config;
    WDF_DRIVER_CONFIG_INIT(&config, HidFilterEvtDeviceAdd);
    return WdfDriverCreate(DriverObject, RegistryPath, WDF_NO_OBJECT_ATTRIBUTES, &config, WDF_NO_HANDLE);
}

static BOOLEAN HidFilterMatchHardwareId(_In_ WDFDEVICE Device)
{
    WDFMEMORY memory = NULL;
    NTSTATUS status;
    size_t length = 0;
    PWCHAR buffer = NULL;
    BOOLEAN matched = FALSE;

    status = WdfDeviceAllocAndQueryProperty(Device, DevicePropertyHardwareID,
                                            WDF_NO_OBJECT_ATTRIBUTES, &memory);
    if (!NT_SUCCESS(status)) {
        return FALSE;
    }

    buffer = (PWCHAR)WdfMemoryGetBuffer(memory, &length);
    if (buffer != NULL && length >= sizeof(WCHAR)) {
        /* multistring: check every entry */
        for (PWCHAR entry = buffer; entry < buffer + (length / sizeof(WCHAR)) && *entry; ) {
            size_t entryChars = wcslen(entry);
            if (_wcsnicmp(entry, TARGET_HWID_PREFIX, wcslen(TARGET_HWID_PREFIX)) == 0) {
                matched = TRUE;
                break;
            }
            entry += entryChars + 1;
        }
    }

    WdfObjectDelete(memory);
    return matched;
}

static BOOLEAN HidFilterCallerAllowed(VOID)
{
    PUNICODE_STRING imageName = NULL;
    BOOLEAN allowed = FALSE;
    NTSTATUS status;

    status = SeLocateProcessImageName(PsGetCurrentProcess(), &imageName);
    if (NT_SUCCESS(status) && imageName != NULL && imageName->Buffer != NULL) {
        UNICODE_STRING suffix;
        RtlInitUnicodeString(&suffix, ALLOWED_IMAGE_NAME);
        if (imageName->Length >= suffix.Length) {
            UNICODE_STRING tail;
            tail.Buffer = (PWCHAR)((PUCHAR)imageName->Buffer + imageName->Length - suffix.Length);
            tail.Length = suffix.Length;
            tail.MaximumLength = suffix.Length;
            if (RtlEqualUnicodeString(&tail, &suffix, TRUE)) {
                allowed = TRUE;
            }
        }
        ExFreePool(imageName);
    }
    return allowed;
}

NTSTATUS HidFilterEvtDeviceAdd(_In_ WDFDRIVER Driver, _Inout_ PWDFDEVICE_INIT DeviceInit)
{
    NTSTATUS status;
    WDF_OBJECT_ATTRIBUTES attributes;
    WDFDEVICE device;
    PDEVICE_CONTEXT context;
    WDF_FILEOBJECT_CONFIG fileConfig;
    WDF_IO_QUEUE_CONFIG queueConfig;

    UNREFERENCED_PARAMETER(Driver);

    WdfFdoInitSetFilter(DeviceInit);

    /* access control hook must be set before device creation */
    WDF_FILEOBJECT_CONFIG_INIT(&fileConfig, HidFilterEvtFileCreate, WDF_NO_EVENT_CALLBACK,
                               WDF_NO_EVENT_CALLBACK);
    WdfDeviceInitSetFileObjectConfig(DeviceInit, &fileConfig, WDF_NO_OBJECT_ATTRIBUTES);

    WDF_OBJECT_ATTRIBUTES_INIT_CONTEXT_TYPE(&attributes, DEVICE_CONTEXT);
    status = WdfDeviceCreate(&DeviceInit, &attributes, &device);
    if (!NT_SUCCESS(status)) {
        return status;
    }

    context = GetDeviceContext(device);
    context->IsTarget = FALSE;

    WDF_IO_QUEUE_CONFIG_INIT_DEFAULT_QUEUE(&queueConfig, WdfIoQueueDispatchParallel);
    queueConfig.EvtIoInternalDeviceControl = HidFilterEvtInternalIoctl;
    return WdfIoQueueCreate(device, &queueConfig, WDF_NO_OBJECT_ATTRIBUTES, WDF_NO_HANDLE);
}

NTSTATUS HidFilterEvtPrepareHardware(_In_ WDFDEVICE Device, _In_ WDFCMRESLIST Raw,
                                     _In_ WDFCMRESLIST Translated)
{
    PDEVICE_CONTEXT context = GetDeviceContext(Device);
    UNREFERENCED_PARAMETER(Raw);
    UNREFERENCED_PARAMETER(Translated);

    context->IsTarget = HidFilterMatchHardwareId(Device);
    return STATUS_SUCCESS;
}

NTSTATUS HidFilterEvtFileCreate(_In_ WDFDEVICE Device, _In_ WDFREQUEST Request,
                                _In_ WDFFILEOBJECT FileObject)
{
    PDEVICE_CONTEXT context = GetDeviceContext(Device);
    UNREFERENCED_PARAMETER(FileObject);

    if (context->IsTarget && !HidFilterCallerAllowed()) {
        WdfRequestComplete(Request, STATUS_ACCESS_DENIED);
        return STATUS_ACCESS_DENIED;
    }

    /* not our device, or an allowed caller: let the stack handle the create */
    WdfRequestComplete(Request, STATUS_SUCCESS);
    return STATUS_SUCCESS;
}

VOID HidFilterEvtInternalIoctl(_In_ WDFQUEUE Queue, _In_ WDFREQUEST Request,
                               _In_ size_t OutputBufferLength, _In_ size_t InputBufferLength,
                               _In_ ULONG IoControlCode)
{
    WDFIOTARGET target = WdfDeviceGetIoTarget(WdfIoQueueGetDevice(Queue));
    WDF_REQUEST_SEND_OPTIONS options;
    NTSTATUS status;

    UNREFERENCED_PARAMETER(OutputBufferLength);
    UNREFERENCED_PARAMETER(InputBufferLength);
    UNREFERENCED_PARAMETER(IoControlCode);

    WDF_REQUEST_SEND_OPTIONS_INIT(&options, WDF_REQUEST_SEND_OPTION_SEND_AND_FORGET);
    status = WdfRequestSend(Request, target, &options);
    if (!NT_SUCCESS(status)) {
        WdfRequestComplete(Request, status);
    }
}
