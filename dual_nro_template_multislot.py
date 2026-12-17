UNICORN_MULTISLOT_TEMPLATE = r"""#include <stdint.h>
#include <stdbool.h>

#define EXPORT __attribute__((visibility("default")))
typedef struct { uint16_t major, minor, patch; char name[64]; } InitParams;
typedef uintptr_t (*DrawModel)(uintptr_t, uintptr_t);
typedef uintptr_t (*LocalPlayer)(uintptr_t);
typedef bool (*HasPlayerFlag)(uintptr_t, uint64_t);
typedef void (*UpdateBounds)(uintptr_t);
extern uintptr_t forge_mem_getMainTextAddr(void);
extern void forge_hook_create(uint32_t result[6], uintptr_t addr, DrawModel hook, DrawModel *original);
extern void forge_log(int level, const char *format, ...);

static uintptr_t base, hunter;
static DrawModel original_draw;
static bool show_destroy, pair_ready;
static const bool zero_geometry_mode = false;
static unsigned tick, last_normal, last_active;
enum { LOCAL_PLAYER = 0x276278, PLAYER_MANAGER = 0x1885b58, MODEL_DRAW = 0x894ff0 };
static uintptr_t word(uintptr_t at) { return *(const uint32_t *)at; }

static void update_hidden_bounds(uintptr_t model) {
    uintptr_t renderer_slot=word(base+0x1838db0);
    if (!renderer_slot) return;
    uintptr_t renderer=word(renderer_slot);
    if (!renderer) return;
    uint32_t frame=word(renderer+0x33f50);
    uint32_t *stamp=(uint32_t *)(model+0x210);
    if (*stamp!=frame) {
        *stamp=frame;
        ((UpdateBounds)word(word(model)+0x5c))(model);
    }
}

typedef struct {
    const char *path;
    uint32_t bones;
    uint32_t vertices;
    uint32_t indices;
    uint32_t vertex_bytes;
} FormSpec;

static const FormSpec normal_forms[] = {
    /* NORMAL_SPECS */
};

static const FormSpec active_forms[] = {
    /* ACTIVE_SPECS */
};

static bool matches_form(uintptr_t res, const FormSpec *spec) {
    if (!res) return false;
    /* Skin Loader compatible: match the 4 geometry numbers without requiring raw path name */
    return word(res+0x68)==spec->bones &&
           word(res+0x8c)==spec->vertices &&
           word(res+0x90)==spec->indices &&
           word(res+0x9c)==spec->vertex_bytes &&
           (spec->path != 0);
}

static bool matches_any(uintptr_t res, const FormSpec *specs, unsigned count) {
    for (unsigned i = 0; i < count; ++i) {
        if (matches_form(res, &specs[i])) return true;
    }
    return false;
}

static bool quest_hunter(uintptr_t p) {
    static const unsigned classes[] = {
        0x1749a88,0x174a354,0x174ac20,0x174b4f0,0x174bdc4,0x174c694,
        0x174cf64,0x174d838,0x174e110,0x174e9e0,0x174f2b4,0x174fb80,
        0x1750450,0x1750d20,0x17515ec
    };
    if (!p) return false;
    uintptr_t table = word(p) - base;
    for (unsigned i = 0; i < sizeof classes / sizeof *classes; ++i)
        if (classes[i] == table) return true;
    return false;
}

static uintptr_t draw_without_geometry(uintptr_t model, uintptr_t context) {
    uintptr_t res = word(model + 0xf0);
    uint32_t *vertices = (uint32_t *)(res + 0x8c);
    uint32_t *indices = (uint32_t *)(res + 0x90);
    float *alpha = (float *)(model + 0x158);
    uint32_t saved_vertices = *vertices;
    uint32_t saved_indices = *indices;
    const float saved_alpha = *alpha;
    update_hidden_bounds(model);
    *alpha = 0.0f;
    *vertices = 0;
    *indices = 0;
    uintptr_t result = original_draw(model, context);
    *vertices = saved_vertices;
    *indices = saved_indices;
    *alpha = saved_alpha;
    return result;
}

static uintptr_t draw(uintptr_t model, uintptr_t context) {
    uintptr_t res = word(model + 0xf0);
    bool is_normal = matches_any(res, normal_forms, sizeof(normal_forms)/sizeof(*normal_forms));
    bool is_active = matches_any(res, active_forms, sizeof(active_forms)/sizeof(*active_forms));
    if (!is_normal && !is_active) return original_draw(model,context);
    bool owned = hunter && (model == hunter || word(model + 0x30) == hunter);
    if (owned) {
        if (is_normal) last_normal = tick;
        else last_active = tick;
    }
    bool destroy = owned && show_destroy;
    if ((is_normal && destroy) || (is_active && !destroy)) {
        if (zero_geometry_mode) return draw_without_geometry(model, context);
        float *alpha = (float *)(model + 0x158);
        const float previous = *alpha;
        if (previous!=0.0f) update_hidden_bounds(model);
        *alpha = 0.0f;
        uintptr_t result = original_draw(model, context);
        *alpha = previous;
        return result;
    }
    return original_draw(model,context);
}

EXPORT void forge_onLoad(InitParams *p) {
    const char name[] = "Unicorn Gundam - Valor";
    p->major=1; p->minor=5; p->patch=1;
    for (unsigned i=0;i<sizeof name;++i) p->name[i]=name[i];
}

EXPORT void forge_onInit(void) {
    base=forge_mem_getMainTextAddr();
    if (!base) return;
    if (word(base+MODEL_DRAW+0x64)!=0xe59400f0 || word(base+MODEL_DRAW+0x70)!=0xed940a56 ||
        word(base+LOCAL_PLAYER+0x18)!=0xe0840100 || word(base+LOCAL_PLAYER+0x1c)!=0xe590001c ||
        word(base+0x639c50)!=0xe3020790 || word(base+0x639c58)!=0xe0850000 ||
        word(base+0x89551c)!=0xfa3d2c || word(base+0x895088)!=0xe5941210 ||
        word(base+0x89509c)!=0xe590105c) {
        forge_log(3,"[unicorn] Unsupported layout");
        return;
    }
    forge_log(1,"[unicorn] multi-slot compatibility v1.2");
    uint32_t hook[6];
    forge_hook_create(hook,base+MODEL_DRAW,draw,&original_draw);
    forge_log(original_draw ? 1 : 3,"[unicorn] model hook %s",original_draw ? "ready" : "unavailable");
}

EXPORT void forge_onUpdate(float dt) {
    (void)dt;
    if (!original_draw) return;
    ++tick;
    uintptr_t manager=word(base+PLAYER_MANAGER);
    uintptr_t player=manager ? ((LocalPlayer)(base+LOCAL_PLAYER))(manager) : 0;
    if (!quest_hunter(player)) player=0;
    if (player!=hunter) {
        hunter=player;
        last_active=last_normal=tick-8;
    }
    uintptr_t equipment=player ? word(player+5060) : 0;
    bool valor_style=equipment && *(const uint8_t *)(equipment+1241)==5;
    bool valor=valor_style && ((HasPlayerFlag)word(word(player)+0x1b0))(player,UINT64_C(0x40000)<<32);
    bool paired=player && tick-last_normal<8 && tick-last_active<8;
    if (paired && !pair_ready) forge_log(1,"[unicorn] armor ready");
    pair_ready=paired;
    bool next=valor && paired;
    if (next!=show_destroy) {
        show_destroy=next;
        forge_log(1,"[unicorn] %s",next ? "active" : "normal");
    }
}
"""
