#ifndef ADDR_H
#define ADDR_H
/* SDTMF text addressing convention (EXPERIMENT ONLY): every frame's text is "DST DE SRC: slice"; the last frame of a message gets " DE SRC" appended if it fits.
 * Bodies are cut into plain slices (no word wrapping; receivers concatenate). Pure functions, no hardware: tested on the PC against tools/sdtmf_addr.py. */
#define ADDR_MAX_CHARS 128
int  addr_valid_call(const char *s);                       /* N0XYZ, N0AB, K1ABC-7 ... (upper case) */
int  addr_valid_dst(const char *s);                        /* a callsign, CQ or ALL */
void addr_upper(char *s);
int  addr_clean(char *body, int n);                        /* CR/LF/TAB -> space in place; returns n, or -1 if any other char is not printable ASCII */
int  addr_frame_count(const char *dst, const char *src, int body_len);       /* frames needed, or -1 if the callsigns leave no room */
int  addr_make(const char *dst, const char *src, const char *body, int body_len, int idx, char *out);   /* frame idx text into out[ADDR_MAX_CHARS+1]; returns its length or -1 */
int  addr_make_ex(const char *dst, const char *src, const char *body, int body_len, int idx, char *out, int sign_last); /* sign_last = 0: no " DE SRC" end signature on the last frame (non-final burst of a split message) */
#endif
