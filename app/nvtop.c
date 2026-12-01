// GPU nvtop view for Flipper Zero. Reads lines from USB CDC channel 1:
//   U <idx> <util%> <memUsedMiB> <memTotMiB> <tempC> <powerW> <powerLimW> <cpu%> <ram%>\n
#include <furi.h>
#include <furi_hal.h>
#include <furi_hal_usb_cdc.h>
#include <gui/gui.h>
#include <input/input.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define MAX_GPU 4
#define HIST 64
#define CH 1

typedef struct {
    int util, mu, mt, temp, pw, pl;
    uint8_t hist[HIST];
    bool seen;
} Gpu;

typedef struct {
    FuriMutex* mutex;
    FuriStreamBuffer* rx;
    Gpu gpu[MAX_GPU];
    int cpu, ram, sel;
    uint32_t last_rx;
} App;

static void draw_bar(Canvas* c, int x, int y, int w, int pct) {
    canvas_draw_frame(c, x, y, w, 6);
    if(pct < 0) pct = 0;
    if(pct > 100) pct = 100;
    canvas_draw_box(c, x + 1, y + 1, (w - 2) * pct / 100, 4);
}

static void cycle_gpu(App* a, int dir) {
    furi_mutex_acquire(a->mutex, FuriWaitForever);
    for(int step = 1; step < MAX_GPU; step++) {
        int next = (a->sel + dir * step + MAX_GPU) % MAX_GPU;
        if(a->gpu[next].seen) {
            a->sel = next;
            break;
        }
    }
    furi_mutex_release(a->mutex);
}

static void render(Canvas* c, void* ctx) {
    App* a = ctx;
    furi_mutex_acquire(a->mutex, FuriWaitForever);
    canvas_clear(c);
    canvas_set_font(c, FontSecondary);
    if(furi_get_tick() - a->last_rx > 3000 || !a->last_rx) {
        canvas_draw_str_aligned(c, 64, 28, AlignCenter, AlignCenter, "Waiting for host...");
        canvas_draw_str_aligned(c, 64, 42, AlignCenter, AlignCenter, "plug into USB host");
    } else {
        if(!a->gpu[a->sel].seen) {
            for(int i = 0; i < MAX_GPU; i++) {
                if(a->gpu[i].seen) {
                    a->sel = i;
                    break;
                }
            }
        }
        Gpu* g = &a->gpu[a->sel];
        char b[40];
        snprintf(b, sizeof b, "GPU%d %d%%  %dC %dW", a->sel, g->util, g->temp, g->pw);
        canvas_draw_str(c, 0, 8, b);
        canvas_draw_str(c, 0, 19, "UTL");
        draw_bar(c, 22, 13, 106, g->util);
        canvas_draw_str(c, 0, 30, "MEM");
        draw_bar(c, 22, 24, 106, g->mt ? g->mu * 100 / g->mt : 0);
        canvas_draw_str(c, 0, 41, "PWR");
        draw_bar(c, 22, 35, 106, g->pl ? g->pw * 100 / g->pl : 0);
        // sparkline of util history
        for(int i = 0; i < HIST; i++) {
            int h = g->hist[i] * 9 / 100;
            canvas_draw_box(c, 2 * i, 63 - h, 2, h + 1);
        }
        snprintf(b, sizeof b, "CPU%d RAM%d", a->cpu, a->ram);
        canvas_draw_str_aligned(c, 127, 51, AlignRight, AlignBottom, b);
        snprintf(
            b,
            sizeof b,
            "%d.%d/%dG",
            g->mu * 10 / 1024 / 10,
            g->mu * 10 / 1024 % 10,
            (g->mt + 512) / 1024);
        canvas_draw_str(c, 0, 51, b);
    }
    furi_mutex_release(a->mutex);
}

static void input_cb(InputEvent* e, void* ctx) {
    furi_message_queue_put((FuriMessageQueue*)ctx, e, 0);
}

static void rx_ep(void* ctx) {
    App* a = ctx;
    uint8_t buf[64];
    int32_t n = furi_hal_cdc_receive(CH, buf, sizeof buf);
    if(n > 0) furi_stream_buffer_send(a->rx, buf, n, 0);
}

static void parse(App* a, char* line) {
    int idx, u, mu, mt, t, pw, pl, cpu, ram;
    if(sscanf(line, "U %d %d %d %d %d %d %d %d %d", &idx, &u, &mu, &mt, &t, &pw, &pl, &cpu, &ram) !=
       9)
        return;
    if(idx < 0 || idx >= MAX_GPU) return;
    if(u < 0) u = 0;
    if(u > 100) u = 100;
    furi_mutex_acquire(a->mutex, FuriWaitForever);
    Gpu* g = &a->gpu[idx];
    g->util = u; g->mu = mu; g->mt = mt; g->temp = t; g->pw = pw; g->pl = pl; g->seen = true;
    memmove(g->hist, g->hist + 1, HIST - 1);
    g->hist[HIST - 1] = u;
    a->cpu = cpu; a->ram = ram;
    a->last_rx = furi_get_tick();
    furi_mutex_release(a->mutex);
}

int32_t nvtop_main(void* p) {
    UNUSED(p);
    App* a = malloc(sizeof(App));
    memset(a, 0, sizeof(App));
    a->mutex = furi_mutex_alloc(FuriMutexTypeNormal);
    a->rx = furi_stream_buffer_alloc(512, 1);
    FuriMessageQueue* q = furi_message_queue_alloc(8, sizeof(InputEvent));

    FuriHalUsbInterface* prev = furi_hal_usb_get_config();
    furi_hal_usb_unlock();
    furi_check(furi_hal_usb_set_config(&usb_cdc_dual, NULL));
    CdcCallbacks cb = {.rx_ep_callback = rx_ep};
    furi_hal_cdc_set_callbacks(CH, &cb, a);

    ViewPort* vp = view_port_alloc();
    view_port_draw_callback_set(vp, render, a);
    view_port_input_callback_set(vp, input_cb, q);
    Gui* gui = furi_record_open(RECORD_GUI);
    gui_add_view_port(gui, vp, GuiLayerFullscreen);

    char line[96];
    size_t li = 0;
    InputEvent e;
    bool run = true;
    while(run) {
        uint8_t ch;
        while(furi_stream_buffer_receive(a->rx, &ch, 1, 0) == 1) {
            if(ch == '\n') {
                line[li] = 0;
                parse(a, line);
                li = 0;
            } else if(li < sizeof line - 1) {
                line[li++] = ch;
            }
        }
        view_port_update(vp);
        if(furi_message_queue_get(q, &e, 100) == FuriStatusOk && e.type == InputTypeShort) {
            if(e.key == InputKeyBack) run = false;
            else if(e.key == InputKeyRight) cycle_gpu(a, 1);
            else if(e.key == InputKeyLeft) cycle_gpu(a, -1);
        }
    }

    furi_hal_cdc_set_callbacks(CH, NULL, NULL);
    furi_hal_usb_set_config(prev, NULL);
    gui_remove_view_port(gui, vp);
    furi_record_close(RECORD_GUI);
    view_port_free(vp);
    furi_message_queue_free(q);
    furi_stream_buffer_free(a->rx);
    furi_mutex_free(a->mutex);
    free(a);
    return 0;
}
