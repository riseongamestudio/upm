        cases = [(['ODIN_INSPECTOR_4_1', '!ODIN_INSPECTOR_4_1'], False),
                 (['ODIN_INSPECTOR_4_1', '!XODIN_INSPECTOR_4_1'], True),
                 (['ODIN_INSPECTOR_4_1', '!ODIN_INSPECTOR_4_1 || FEATURE'], False),
                 (['ODIN_INSPECTOR_4_1', '! ODIN_INSPECTOR_4_1'], False),
                 (['ODIN_INSPECTOR_4_1', '!ODIN_INSPECTOR_4_1 || FEATURE'], False),
                 (['ODIN_INSPECTOR_4_1', '!ODIN_INSPECTOR_4_1'], False),
                 (['ODIN_INSPECTOR_4_1 || FEATURE'], False), (['ODIN_INSPECTOR_4_1'], True), ([], False)]
