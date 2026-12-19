- Take source & destination from user and return n routes, increasing in amound of "eco-friendly"-ness.
    (User's perspective)

1. Obtain (srouce, destination) from frontend on Router(api).
2. Send (s, d) to C++ engine along with the nodes on the surface in between s and d.    \[How will C++ engine gain access to the road network?\]\[Do we extract it on server and send it to C++ with (s, d) or do we have C++ engine request the database by itself?\]
3. Get (order_id, 0 ... n routes) and send to frontend to display.
    (Req res cycle)

1. ML daemon takes features and calcualates congestion factors. \[Are congestion factors the only thing that is required to find the routes between places?\]\[Should the C++ engine also take in reoad distances from db and other factors with congestion factors\(cf\)\]\(to be able to serve more preferences or the sort, e.g. take the shorter of the eco friendly routes, etc etc.\)
2. Another daemon updates the cf values in a fast access DB for C++ engine to retrieve them from.   \(This was being done by a while true loop using redis pipelining, but now I'm deliberating having a pub sub system which works somewhat like this: a. The Ml daemon runs in the background and recalculates the cf for a complete area. b. The event is published and any worker assigned to that area, takes input from ML daemon or intermittent storage service and stores it into a DB that C++ will access for cfs. c.The ML daemon moves onto the next city or district or any area. This decouples the ML daemon from also having to feed the data in the C++'s storage.\)
    (ML & eco-friendly part of our project)