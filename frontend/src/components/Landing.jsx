export default function Landing() {
  return <div className="landing">
    <b className="brand"><i className="logo">R</i>RideWise</b>
    <div><h1>Event-aware driver repositioning for Bengaluru</h1>
      <p>Forecast demand across six zones, then help each driver decide where to work next.</p></div>
    <div className="cards">
      <a className="panel card" href="#driver"><span className="badge high">For drivers</span><h2>Driver app</h2>
        <p>Simple, personal suggestions on a map, in English, Kannada, Hindi, Tamil, Telugu and Malayalam. Drivers accept or decline.</p><b>Open the driver app →</b></a>
      <a className="panel card" href="#centre"><span className="badge medium">For operators</span><h2>Control centre</h2>
        <p>Demand forecast, shortage and surplus zones, driver allocation with reasons, and a before-and-after simulation.</p><b>Open the control centre →</b></a>
    </div>
    <small>Prototype. It uses simulated Bengaluru data unless a backend is connected; the badge on each screen says which.</small>
  </div>
}
