// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import "../src/MakarCoin.sol";
import "../src/ConditionalTokens.sol";
import "../src/NegRiskAdapter.sol";
import "../src/TestOracle.sol";
import "../src/CTFExchange.sol";

contract DeployAllScript {
    struct DeploymentResult {
        address makarCoin;
        address conditionalTokens;
        address negRiskAdapter;
        address testOracle;
        address ctfExchange;
    }

    function run(address operator) external returns (DeploymentResult memory result) {
        MakarCoin makarCoin = new MakarCoin("MakarCoin", "MKR");
        ConditionalTokens ctf = new ConditionalTokens();
        NegRiskAdapter adapter = new NegRiskAdapter(ctf);
        TestOracle oracle = new TestOracle();
        CTFExchange exchange = new CTFExchange(makarCoin, ctf, operator);

        result = DeploymentResult({
            makarCoin: address(makarCoin),
            conditionalTokens: address(ctf),
            negRiskAdapter: address(adapter),
            testOracle: address(oracle),
            ctfExchange: address(exchange)
        });
    }
}
