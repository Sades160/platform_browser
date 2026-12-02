#pragma once
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>

#define WINAPI
#define CALLBACK
#define APIENTRY
#define MAX_PATH 260
#define INVALID_HANDLE_VALUE ((HANDLE)(intptr_t)-1)
#define INVALID_FILE_ATTRIBUTES ((DWORD)-1)
#define FILE_ATTRIBUTE_DIRECTORY 0x10
#define FILE_ATTRIBUTE_NORMAL 0x80
#define EXCEPTION_EXECUTE_HANDLER 1
#define EXCEPTION_CONTINUE_SEARCH 0
#define MB_OK 0
#define MB_ICONERROR 0x10
#define MB_ICONWARNING 0x30
#define MB_ICONINFORMATION 0x40
#define MEM_COMMIT 0x1000
#define MEM_RESERVE 0x2000
#define MEM_RELEASE 0x8000
#define MEM_TOP_DOWN 0x100000
#define PAGE_READWRITE 0x04
#define TRUE 1
#define FALSE 0

typedef int BOOL;
typedef void VOID;
typedef unsigned short USHORT;
typedef void *PVOID;
typedef unsigned char BYTE;
typedef unsigned short WORD;
typedef unsigned long DWORD;
typedef long LONG;
typedef unsigned long ULONG;
typedef long long LONGLONG;
typedef size_t SIZE_T;
typedef void *HANDLE;
typedef void *HMODULE;
typedef void *HINSTANCE;
typedef void *HWND;
typedef void *LPVOID;
typedef const void *LPCVOID;
typedef char *LPSTR;
typedef const char *LPCSTR;
typedef wchar_t WCHAR;
typedef union { struct { DWORD LowPart; LONG HighPart; }; LONGLONG QuadPart; } LARGE_INTEGER;
typedef struct { DWORD ExceptionCode; DWORD ExceptionFlags; void *ExceptionRecord; void *ExceptionAddress; } EXCEPTION_RECORD;
typedef struct { DWORD Eip, Esp, Eax, Ebx, Ecx, Edx, Ebp, Esi, Edi, EFlags; } CONTEXT;
typedef struct { EXCEPTION_RECORD *ExceptionRecord; CONTEXT *ContextRecord; } EXCEPTION_POINTERS;
typedef LONG (*LPTOP_LEVEL_EXCEPTION_FILTER)(EXCEPTION_POINTERS *);
typedef struct { DWORD dwFileAttributes; char cFileName[MAX_PATH]; } WIN32_FIND_DATAA;
typedef void (*LPFIBER_START_ROUTINE)(void *);
typedef struct { void *lpMinimumApplicationAddress; void *lpMaximumApplicationAddress; DWORD dwPageSize; DWORD dwAllocationGranularity; } SYSTEM_INFO;

#ifdef __cplusplus
extern "C" {
#endif
void *pc_web_current_fiber(void);
int pc_web_is_fiber(void);
void *pc_web_create_fiber(size_t stack, LPFIBER_START_ROUTINE start, void *parameter);
void pc_web_switch_fiber(void *fiber);
void *pc_web_convert_thread(void *parameter);
void pc_web_delete_fiber(void *fiber);
void pc_web_message_box(const char *text, const char *title);
#ifdef __cplusplus
}
#endif

static inline HMODULE GetModuleHandleA(const char *) { return 0; }
static inline HMODULE GetModuleHandleW(const wchar_t *) { return 0; }
static inline DWORD GetModuleFileNameA(HMODULE, char *out, DWORD size) { if (size < 10) return 0; memcpy(out, "/app/game", 10); return 9; }
static inline HANDLE GetCurrentProcess(void) { return (HANDLE)(intptr_t)-1; }
static inline BOOL ReadProcessMemory(HANDLE, const void *address, void *out, SIZE_T size, SIZE_T *read) { if (!address) { if (read) *read = 0; return FALSE; } memcpy(out, address, size); if (read) *read = size; return TRUE; }
static inline LPTOP_LEVEL_EXCEPTION_FILTER SetUnhandledExceptionFilter(LPTOP_LEVEL_EXCEPTION_FILTER) { return 0; }
static inline HANDLE FindFirstFileA(const char *, WIN32_FIND_DATAA *) { return INVALID_HANDLE_VALUE; }
static inline BOOL FindNextFileA(HANDLE, WIN32_FIND_DATAA *) { return FALSE; }
static inline BOOL FindClose(HANDLE) { return TRUE; }
static inline BOOL SetCurrentDirectoryA(const char *) { return TRUE; }
static inline int MessageBoxA(HWND, const char *text, const char *title, unsigned) { pc_web_message_box(text, title); return 1; }
static inline void ExitProcess(unsigned code) { exit((int)code); }
static inline HANDLE GetProcessHeap(void) { return (HANDLE)1; }
static inline void *HeapAlloc(HANDLE, DWORD flags, SIZE_T size) { return (flags & 8) ? calloc(1, size) : malloc(size); }
static inline BOOL HeapFree(HANDLE, DWORD, void *p) { free(p); return TRUE; }
static inline LONG InterlockedExchange(volatile LONG *target, LONG value) { LONG old = *target; *target = value; return old; }
static inline LONG InterlockedIncrement(volatile LONG *target) { return ++*target; }
static inline LONG InterlockedDecrement(volatile LONG *target) { return --*target; }
static inline LONG InterlockedCompareExchange(volatile LONG *target, LONG value, LONG compare) { LONG old = *target; if (old == compare) *target = value; return old; }
static inline void *GetCurrentFiber(void) { return pc_web_current_fiber(); }
static inline BOOL IsThreadAFiber(void) { return pc_web_is_fiber(); }
static inline void *CreateFiber(SIZE_T stack, LPFIBER_START_ROUTINE start, void *parameter) { return pc_web_create_fiber(stack, start, parameter); }
static inline void SwitchToFiber(void *fiber) { pc_web_switch_fiber(fiber); }
static inline void *ConvertThreadToFiber(void *parameter) { return pc_web_convert_thread(parameter); }
static inline void DeleteFiber(void *fiber) { pc_web_delete_fiber(fiber); }
static inline void Sleep(DWORD) {}
static inline void GetSystemInfo(SYSTEM_INFO *info) { info->lpMinimumApplicationAddress = 0; info->lpMaximumApplicationAddress = 0; info->dwPageSize = 4096; info->dwAllocationGranularity = 65536; }
static inline void *VirtualAlloc(void *, SIZE_T size, DWORD, DWORD) { void *p = aligned_alloc(16, (size + 15) & ~(SIZE_T)15); if (p) memset(p, 0, size); return p; }
static inline BOOL VirtualFree(void *p, SIZE_T, DWORD) { free(p); return TRUE; }
static inline USHORT CaptureStackBackTrace(DWORD, DWORD, void **, DWORD *hash) { if (hash) *hash = 0; return 0; }
static inline DWORD GetTickCount(void) { return 0; }
static inline void OutputDebugStringA(const char *) {}
static inline void DebugBreak(void) { __builtin_trap(); }
