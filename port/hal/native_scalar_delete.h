#pragma once

// The manual native vtables must accept MSVC's scalar deleting-destructor
// flag. A qualified destructor call avoids dispatching back into the wrapper.
template<class T>
void *pc_native_scalar_delete(void *self, unsigned flags)
{
    static_cast<T *>(self)->T::~T();
    if (flags & 1u) T::operator delete(self);
    return self;
}

template<class T>
void *pc_native_d1(void *self)
{
    static_cast<T *>(self)->T::~T();
    return self;
}

template<class T>
void pc_native_d0(void *self)
{
    pc_native_scalar_delete<T>(self, 1u);
}

#if defined(__EMSCRIPTEN__)
#define PC_NATIVE_DTOR_SLOTS(T, fn) (void *)pc_native_d1<T>, (void *)pc_native_d0<T>
#else
#define PC_NATIVE_DTOR_SLOTS(T, fn) (void *)fn, (void *)fn
#endif
