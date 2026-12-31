import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

if len(sys.argv) > 1 and sys.argv[1] in {
    "--wait", "--check", "--dry", "--status", "--now",
    "--install-task", "--remove-task",
}:
    import rush

    rush.main()
else:
    from gui import main

    main()
