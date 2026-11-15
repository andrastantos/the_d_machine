struct s1 { int a; }; struct s2 { int a, b; }; struct s3 { char c; }; struct s4 { char c, d, e; };
struct s1 f1 (void) { struct s1 r = { 1 }; return r; }
struct s2 f2 (void) { struct s2 r = { 1, 2 }; return r; }
struct s3 f3 (void) { struct s3 r = { 1 }; return r; }
struct s4 f4 (void) { struct s4 r = { 1, 2, 3 }; return r; }
